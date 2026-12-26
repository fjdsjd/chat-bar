"""Compare continuous controls on identical, newly written test lines."""
import json
import time
import argparse
import os
from worker import configure, Voice, PROFILE, RUNTIME


def run(compare_x):
    configure()
    import torch
    import numpy as np
    import soundfile as sf
    import parselmouth as pm
    from performance import AXES
    suffix = "-sft-continuous" if os.environ.get("CHAT_BAR_TTS_BASELINE") != "1" else "-continuous"
    output = RUNTIME / "samples" / (PROFILE.stem + suffix)
    output.mkdir(exist_ok=True, parents=True)
    t = time.perf_counter()
    model = Voice()
    result = {"startup": round(time.perf_counter()-t,2), "results":[]}
    phrases = [
        ("zh", "亲爱的，你真的要选这一杯吗？"),
        ("ja", "ダーリン、本当にそのグラスでいいの？"),
    ]
    for lang,text in phrases:
        for i,params in enumerate([(-.65,-.5,-.65,-.7,-.65),(0,0,0,0,0),(.65,.6,.7,.6,.6)]):
            for use_codes in ((False,True) if compare_x and lang=="zh" else (lang=="ja",)):
                start = time.perf_counter()
                delivery = dict(zip(AXES,params))
                y,rate,key = model.synthesize(text,lang,delivery,use_codes=use_codes)
                elapsed = round(time.perf_counter()-start,3)
                path = output / f"{lang}-{i}{'-icl' if use_codes and lang=='zh' else ''}.wav"
                sf.write(path,y,rate,subtype="PCM_16")
                pitch = pm.Sound(y,sampling_frequency=rate).to_pitch_ac(
                    time_step=.01,pitch_floor=100,pitch_ceiling=680)
                f0 = pitch.selected_array["frequency"]
                f0 = f0[f0>0]
                record = dict(text=text, file=path.name, delivery=delivery, reference=key,
                              codes=use_codes, generated_s=elapsed, duration_s=round(len(y)/rate,3),
                              pitch_Hz=round(float(np.median(f0)),1),
                              dynamic_st=round(float(12*np.log2(np.percentile(f0,90)/np.percentile(f0,10))),2),
                              ending_st=round(float(12*np.log2(np.median(f0[-10:])/np.median(f0[-30:-10]))),2),
                              dbfs=round(float(10*np.log10(np.mean(y*y))),1),
                              gpu_peak_MiB=round(torch.cuda.max_memory_allocated()/2**20))
                print(json.dumps(record,ensure_ascii=False),flush=True)
                result["results"].append(record)
                (output/"comparison.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-x", action="store_true")
    run(parser.parse_args().compare_x)
