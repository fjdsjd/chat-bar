"""Optional offline, unprompted transcription check using the mod's ASR."""
from pathlib import Path
import argparse
import ctypes
import json
import os
import re
import sys
import wave


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders",nargs="+")
    args=cli.parse_args()
    import numpy as np
    sys.dont_write_bytecode=True
    root=Path(__file__).resolve().parents[1]/".runtime"
    lib=root/"deps/Scripts"
    sys.path.insert(0,str(root/"deps"))
    handle=os.add_dll_directory(str(lib))
    runtime=ctypes.WinDLL(str(lib/"onnxruntime.dll"))
    import sherpa_onnx
    data=root/"models/asr"
    recognizer=sherpa_onnx.OfflineRecognizer.from_sense_voice(model=str(data/"model.int8.onnx"),
        tokens=str(data/"tokens.txt"),num_threads=3,use_itn=True)
    for folder in args.folders:
        directory=root/"voice/samples"/folder
        report={}
        for path in sorted(directory.glob("*.wav")):
            with wave.open(str(path),"rb") as wav:
                assert wav.getsampwidth()==2 and wav.getnchannels()==1
                signal=np.frombuffer(wav.readframes(wav.getnframes()),"<i2").astype("float32")/32768.
                stream=recognizer.create_stream()
                stream.accept_waveform(wav.getframerate(),signal)
                recognizer.decode_stream(stream)
                report[path.name]=re.sub(r"<\|.*?\|>","",stream.result.text).strip()
        print(folder,json.dumps(report,ensure_ascii=False),flush=True)
        (directory/"sensevoice.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")


if __name__=="__main__":
    main()
