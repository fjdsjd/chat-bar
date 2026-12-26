"""Build and verify Japanese training data shared by GPT-SoVITS symbols2 models.

Run via .runtime/voice/python/python.exe -X utf8 -s voice/gptsovits_data.py.
The original WAVs are linked for read-only use. All derived samples belong in
other directories. --audit checks existing files without regenerating them.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

if __package__:
    from .gsv_ja import clean_ja
else:
    from gsv_ja import clean_ja

ROOT = Path(__file__).resolve().parents[1]
VOICE = ROOT / '.runtime/voice'
GSV = VOICE / 'gsv'
OUTPUT = GSV / 'data'
WAVS = OUTPUT / 'wavs'
if __package__:
    from .dev_paths import dev_path
else:
    from dev_paths import dev_path

LAB = dev_path("CHAT_BAR_VOICE_LAB", "sources/build-27229662")
GAME = ROOT / 'story/.extract/story.jsonl'
# No dialogue from an adapted project is used. All missing transcriptions
# require a manually checked key or an audible, reviewed Japanese recording.
EXTRA = {
    'BATTLE_TRICK_PUKEYKISS_000_': 'BATTLE_TRICK_PUKEYKISS_000',
    **{f'EVE_020_{n:03d}':f'EVE_END01_{n:03d}' for n in range(0,61,10)},
    **{f'EVE_270_{n:03d}':f'EVE_CHALLENGE_100_{n:03d}' for n in range(0,21,10)},
}
NONVERBAL = {'EVE_090_030':'brief nonlexical vocalization','EVE_240_040':'audible breath / sigh'}
MASKED = {'PAST_010_080', 'PAST_010_090'}  # Audible noise at the original ■■.
# These four 12.25 s clips contain the following line as well, unlike the
# short trailing-underscore variant. Confirmed by individual listening.
COMBINED = {f'BATTLE_TRICK_PUKEYKISS_{n:03d}': f'BATTLE_TRICK_PUKEYKISS_{n+1:03d}'
            for n in range(0,31,10)}


def check_asr():
    """Offline second opinion for the eleven alternate asset IDs. Never use
    the recognizer's free-form guesses as the script or training transcript.
    """
    import ctypes
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly

    deps = VOICE.parent/'deps'
    sys.path.append(str(deps))
    model = VOICE.parent/'models/asr'
    review = OUTPUT/'review'
    review.mkdir(parents=True, exist_ok=True)
    with os.add_dll_directory(str(deps/'Scripts')):
        ort = ctypes.WinDLL(str(deps/'Scripts/onnxruntime.dll'))
        import sherpa_onnx
        report = []
        for language in ('ja', 'auto'):
            recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model/'model.int8.onnx'), tokens=str(model/'tokens.txt'),
                num_threads=3, language=language, use_itn=False, provider='cpu')
            for key in EXTRA:
                wave, sr = sf.read(WAVS/(key+'.wav'), dtype='float32')
                sample = resample_poly(wave,16000,sr) if sr!=16000 else wave
                sample = .8*sample/max(1e-8,np.abs(sample).max())
                sf.write(review/(key+'.wav'), sample, 16000, subtype='PCM_16')
                stream = recognizer.create_stream()
                stream.accept_waveform(16000,sample)
                recognizer.decode_stream(stream)
                report.append(dict(key=key,language=language,text=stream.result.text))
            del recognizer
        write(review/'sensevoice.json',json.dumps(report,ensure_ascii=False,indent=2))


def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def write(p, text):
    t = p.with_suffix(p.suffix+'.part')
    t.write_text(text, encoding='utf8', newline='\n')
    t.replace(p)


def table():
    t = {}
    for line in GAME.read_text('utf8').splitlines():
        record = json.loads(line)
        if record['type'] != 'LocalizeTextData':
            continue
        props = record['properties']
        ja = props['Languages'].index('ja')
        for row in props['LocalizeTexts']:
            t[row['Key']] = row['Texts'][ja] or ''
    return t


def verified():
    audit = VOICE/'verification'
    proof = json.loads((audit/'summary.json').read_text('utf8'))
    if not proof['ok'] or not proof['installed_count'] == proof['identical_binka'] == 709:
        raise RuntimeError('Run voice/verify_sources.py before rebuilding.')
    catalog = VOICE/'prosody.json'
    if digest(catalog)!=proof['hashes']['prosody'] or digest(audit/'current.jsonl')!=proof['hashes']['current']:
        raise RuntimeError('Source proof is out of date.')
    raw = {r['key']:r for r in map(json.loads,(audit/'comparison.jsonl').read_text('utf8').splitlines())}
    rows = json.loads(catalog.read_text('utf8'))['rows']
    if len(rows)!=len(raw) or len(raw)!=709:
        raise ValueError('Unexpected number of game voices')
    WAVS.mkdir(parents=True, exist_ok=True)
    for r in rows:
        key = r['key']
        src = (LAB/r['source']).resolve()
        wav = WAVS/(key+'.wav')
        if not src.is_relative_to(LAB) or not re.fullmatch('[A-Za-z0-9_-]+',key):
            raise ValueError(key)
        checks = raw[key]
        if not all(checks[k] for k in ('codec_match','original_wav_ok','original_binka_ok','paths_match')):
            raise ValueError('Mismatch '+key)
        if checks['wav_file_sha256']!=r['sha256'] or digest(src)!=r['sha256']:
            raise ValueError('WAV mismatch '+key)
        if not wav.exists():
            try:
                os.link(src,wav)
            except OSError:
                shutil.copyfile(src,wav)
        if not wav.samefile(src) and digest(wav)!=r['sha256']:
            raise ValueError('Linked WAV mismatch '+key)
        r['linked'] = wav.samefile(src)
    return rows


def build(base):
    t = table()
    rows = verified()
    samples, phones, audit = [],[],[]
    for r in rows:
        key = r['key']
        ref = t.get(key,'')
        source = 'ja-key'
        text = r['text']
        if text:
            if re.sub(r'\s','',text)!=re.sub(r'\s','',ref):
                raise ValueError('Installed Japanese text mismatch '+key)
        elif base:
            continue
        else:
            text = t[EXTRA[key]]
            source = 'ja-alias-asr-audition'
        if key in COMBINED:
            text = t[key]+t[COMBINED[key]]
            source = 'ja-combined-audition'
        text = text.replace('\n','').replace('\r','').replace('\t',' ').strip()
        if not text or '|' in text:
            raise ValueError('Invalid transcript '+key)
        seq,word2ph,norm = clean_ja(text)
        if not seq or 'UNK' in seq or any(v in norm for v in '\r\n\t'):
            raise ValueError('Empty or unknown phones, or invalid text '+key)
        wav = WAVS/(key+'.wav')
        samples.append(f'{wav.as_posix()}|fam|ja|{text}\n')
        phones.append(f"{wav.name}\t{' '.join(seq)}\t{word2ph}\t{norm}\n")
        audit.append(dict(key=key,text=text,source=source,ja_key=EXTRA.get(key,key),nonverbal=NONVERBAL.get(key),seconds=r['duration'],sha256=r['sha256'],
                          linked=r['linked'],nphones=len(seq),unk=seq.count('UNK')))
        if key in COMBINED:
            audit[-1]['ja_keys']=[key,COMBINED[key]]
    if len(samples)!=(698 if base else 709):
        raise ValueError('Unexpected number of training records')
    suffix = 'base' if base else 'train'
    write(OUTPUT/(suffix+'.list'), ''.join(samples))
    write(OUTPUT/(suffix+'.jsonl'), ''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in audit))
    write(OUTPUT/('2-name2text-base.txt' if base else '2-name2text.txt'), ''.join(phones))
    if base and not (OUTPUT/'2-name2text.txt').exists():
        write(OUTPUT/'2-name2text.txt', ''.join(phones))
    print('text',len(samples),'phones',sum(r['nphones'] for r in audit),'unknown',sum(r['unk'] for r in audit))


def revised():
    """Prepare a separate, corrected list while the first run remains immutable."""
    target = OUTPUT/'review/corrected'
    target.mkdir(parents=True,exist_ok=True)
    ja = table()
    rows = [json.loads(line) for line in (OUTPUT/'train.jsonl').read_text('utf8').splitlines()]
    samples,phones,updated = [],[],set()
    original = dict((line.split('\t')[0],line) for line in
                    (OUTPUT/'2-name2text.txt').read_text('utf8').splitlines())
    for row in rows:
        key = row['key']
        wav = WAVS/(key+'.wav')
        if key in COMBINED:
            if row['seconds']!=12.25 or digest(wav)!=row['sha256']:
                raise ValueError('Unexpected source '+key)
            second = COMBINED[key]
            row.update(text=ja[key]+ja[second],ja_keys=[key,second],source='ja-combined-audition')
            updated.add(key)
        seq, word2ph, norm = clean_ja(row['text'])
        if not seq or 'UNK' in seq:
            raise ValueError('Unexpected phones '+key)
        row.update(nphones=len(seq),unk=seq.count('UNK'))
        line = f"{wav.name}\t{' '.join(seq)}\t{word2ph}\t{norm}"
        if key not in updated and line!=original[wav.name]:
            raise ValueError('Unexpected change '+key)
        samples.append(f"{wav.as_posix()}|fam|ja|{row['text']}\n")
        phones.append(line+'\n')
    if len(rows)!=709 or updated!=set(COMBINED):
        raise ValueError('Missing recordings')
    write(target/'train.list',''.join(samples))
    write(target/'train.jsonl',''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows))
    write(target/'2-name2text.txt',''.join(phones))
    report = dict(recordings=len(rows),distinct_waveforms=len({r['sha256'] for r in rows}),
                  combined=COMBINED,unchanged=len(rows)-len(updated),
                  phone_count=sum(r['nphones'] for r in rows),unknown=0,
                  hashes={f:digest(target/f) for f in ('train.list','train.jsonl','2-name2text.txt')})
    write(target/'alignment.json',json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('Corrected',len(updated),'combined recordings. Unchanged',len(rows)-len(updated),target)


def audit_data():
    """Prove that the complete list, phonemes and original JA keys agree."""
    from text.symbols2 import symbols
    ja = table()
    rows = [json.loads(line) for line in (OUTPUT/'train.jsonl').read_text('utf8').splitlines()]
    samples = (OUTPUT/'train.list').read_text('utf8').splitlines()
    codes = (OUTPUT/'2-name2text.txt').read_text('utf8').splitlines()
    if len(set(r['key'] for r in rows))!=709 or len(rows)!=709:
        raise ValueError('Expected 709 distinct recordings')
    for row,sample,code in zip(rows,samples,codes,strict=True):
        key = row['key']
        name, speaker, lang, transcript = sample.split('|')
        filename, phones, word2ph, norm = code.split('\t')
        path = WAVS/(key+'.wav')
        ref = ja[EXTRA.get(key,key)]
        if key in COMBINED:
            ref += ja[COMBINED[key]]
        seq, _, actual = clean_ja(transcript)
        if (Path(name)!=path or filename!=path.name or lang!='ja' or speaker!='fam'
                or transcript!=row['text'] or word2ph!='None' or seq!=phones.split()
                or norm!=actual or 'UNK' in seq or not set(seq)<=set(symbols)
                or re.sub(r'\s','',ref)!=re.sub(r'\s','',transcript)
                or row['ja_key']!=EXTRA.get(key,key) or digest(path)!=row['sha256']):
            raise ValueError('Invalid training row '+key)
    report = dict(
        recordings=len(rows), hardlinks=sum(r['linked'] for r in rows),
        direct_keys=len(rows)-len(EXTRA), original_ja_aliases=EXTRA,
        combined=COMBINED,distinct_waveforms=len({r['sha256'] for r in rows}),
        seconds=round(sum(r['seconds'] for r in rows),3),
        phone_count=sum(r['nphones'] for r in rows), unknown=sum(r['unk'] for r in rows),
        nonverbal=NONVERBAL, original_masking_noise=sorted(MASKED),
        hashes={f:digest(OUTPUT/f) for f in ('train.list','train.jsonl','2-name2text.txt')},
        original_text_index_sha256=digest(GAME))
    write(OUTPUT/'alignment.json',json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('Verified',len(rows),'recordings and Japanese labels')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--base',action='store_true')
    actions.add_argument('--audit',action='store_true')
    actions.add_argument('--asr-check',action='store_true')
    actions.add_argument('--revised',action='store_true')
    options = parser.parse_args()
    sys.path[:0] = [str(p) for p in (GSV/'ja', GSV/'site', GSV/'GPT-SoVITS/GPT_SoVITS', VOICE/'site')]
    if options.revised:
        revised()
    elif options.asr_check:
        check_asr()
    elif options.audit:
        audit_data()
    else:
        build(options.base)

