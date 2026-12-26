"""Japanese phoneme normalization shared by training and inference."""
import re


def clean_ja(text, version='v2'):
    """GPT-SoVITS Japanese front end, using only the symbols in symbols2."""
    from text import japanese
    from text.symbols2 import symbols
    prepared = text.replace('%','-').replace('￥',',')
    prepared = re.sub('[―■]+','…',prepared)
    prepared = re.sub('[「」『』”“]','',prepared).replace('　',' ')
    prepared = re.sub('[〜～]+','ー',prepared)
    norm = japanese.text_normalize(prepared)
    phones = []
    for ph in japanese.g2p(norm):
        if ph in symbols:
            phones.append(ph)
        elif ph=='#':
            # An accent-phrase boundary, not a spoken phoneme or a pause.
            continue
        elif ph=='gw':
            phones.extend(['g','w'])
        else:
            phones.append('UNK')
    return phones,None,norm
