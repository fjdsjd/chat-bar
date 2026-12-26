"""Examine long silent units in training and reference prompts without a model."""
from collections import Counter
from itertools import groupby
import json
import wave

import numpy as np

from gsv_common import DATA,ROOT,digest,semantics


def analyze():
    training=semantics()
    padded=DATA/"prompt-padded.tsv"
    refs={a.removesuffix(".wav"):list(map(int,b.split())) for a,b in
          (line.split("\t") for line in padded.read_text("utf8").splitlines()[1:])}
    assert set(training)==set(refs) and len(training)==709
    code_rows=[]
    energy=[]
    for k,ids in training.items():
        with wave.open(str(DATA/"5-wav32k"/(k+".wav")),"rb") as f:
            assert f.getframerate()==32000 and f.getnchannels()==1 and f.getsampwidth()==2
            block=np.frombuffer(f.readframes(len(ids)*1280),"<i2").astype(np.float32)/32768
        rms=np.sqrt((block.reshape(len(ids),1280)**2).mean(1))
        code_rows.extend(ids)
        energy.extend(20*np.log10(np.maximum(rms,1.e-6)))
    codes,db=np.array(code_rows),np.array(energy)
    def analyze_sequence(rows):
        count=Counter(t for seq in rows.values() for t in seq)
        tail=Counter(t for seq in rows.values() for t in seq[-15:])
        longest=[]
        for k,seq in rows.items():
            longest.append(max((len(list(g)) for t,g in groupby(seq) if t==486),default=0))
        return dict(total=sum(count.values()),unit486=count[486],terminal_486=sum(s[-1]==486 for s in rows.values()),
                    last15_unit486=tail[486],last15_ratio=tail[486]/sum(tail.values()),
                    max_run_percentiles=np.percentile(longest,[50,90,95,99,100]).tolist())
    report=dict(training=analyze_sequence(training),padded=analyze_sequence(refs),
                train_sha256=digest(DATA/"6-name2semantic.tsv"),padded_sha256=digest(padded),
                median_dbfs=float(np.median(db)),median_dbfs_by_code={
                    str(k):float(np.median(db[codes==k])) for k in (280,105,486,271,536)},
                quiet_counts={str(k):[int((db[codes==k]<-45).sum()),int((codes==k).sum())]
                              for k in (280,105,486,271,536)},
                quiet_over_95=[k for k,n in Counter(code_rows).most_common() if n>=100 and np.mean(db[codes==k]<-45)>=.95],
                portion_unit486_below_minus45_dbfs=float(np.mean(db[codes==486]<-45)))
    (ROOT/"pause-audit.json").write_text(json.dumps(report,indent=2),"utf8")
    print(report)


if __name__=="__main__":
    analyze()
