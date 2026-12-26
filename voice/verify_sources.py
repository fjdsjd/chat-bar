"""Compare the installed audio streams with the exact inputs of the voice models."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[1]
VOICE=ROOT/".runtime/voice"
OUT=VOICE/"verification"
INDEX=ROOT/"story/.extract"
if __package__:
    from .dev_paths import dev_path
else:
    from dev_paths import dev_path

STEAM=dev_path("CHAT_BAR_STEAMAPPS", "sources/steamapps")
LAB=dev_path("CHAT_BAR_VOICE_LAB", "sources/build-27229662")
GAME="PUKEY_GODDESS_SHOT_TRICK"
PREFIX=GAME+"/Content/Bacchus/Audio/Voice/"


def sha(path):
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file,"sha256").hexdigest()


def keyed(rows,key):
    result={}
    for row in rows:
        name=row[key]
        if name in result:
            raise ValueError("Duplicate voice "+name)
        result[name]=row
    return result


def main():
    OUT.mkdir(exist_ok=True,parents=True)
    build=lambda:re.search(r'"buildid"\s+"(\d+)"',(STEAM/"appmanifest_4150720.acf").read_text("utf8"))[1]
    before=build()
    paks=STEAM/"common"/GAME/GAME/"Content/Paks"
    mapping=INDEX/"current.usmap"
    oodle=LAB/"oo2core_9_win64.dll"
    source=OUT/"current.jsonl"
    subprocess.run(["dotnet","run","--project",ROOT/"voice/VoiceCheck.csproj","--artifacts-path",OUT/"build",
                    "--",paks,mapping,oodle,source],check=True)
    if before!=build():
        raise RuntimeError("Steam build changed while checking")
    indexed=[p for p in (INDEX/"paths.txt").read_text("utf8").splitlines() if p.startswith(PREFIX)]
    catalog=VOICE/"prosody.json"
    records=json.loads(catalog.read_text("utf8"))
    original=keyed(records["rows"],"key")
    current=keyed(map(json.loads,source.read_text("utf8").splitlines()),"key")
    if not current or not original or sorted(indexed)!=sorted(v["path"] for v in current.values()):
        raise RuntimeError("Empty or inconsistent installed game index")
    old=LAB/"audio-decoded/full-runtime-r2168/results.jsonl"
    decoded=keyed([v for v in map(json.loads,old.read_text("utf8").splitlines())
                   if v["package_path"].startswith(PREFIX)],"name")
    if set(decoded)!=set(original):
        raise RuntimeError("Unexpected differences in prior lab inventory")
    proof=[]
    for k,record in original.items():
        prev=decoded[k]
        match=current.get(k,{})
        raw=Path(prev["source_path"])
        wav=LAB/record["source"]
        if not all(path.resolve().is_relative_to(LAB) for path in (raw,wav)):
            raise ValueError("Unexpected file outside source directory")
        old_binka=sha(raw)
        pcm=sha(wav)
        proof.append(dict(key=k,raw_file_sha256=old_binka,wav_file_sha256=pcm,
            original_binka_ok=(old_binka==prev["source_sha256"]==record["binka_sha256"]),
            original_wav_ok=(pcm==prev["outputs"][0]["sha256"]==record["sha256"]),
            paths_match=(match.get("path")==prev["package_path"] and match.get("object_path")==prev["object_path"]),
            codec_match=(match.get("format")==prev["source_format"]=="BINKA" and
                         match.get("bytes")==raw.stat().st_size and old_binka==match.get("binka_sha256"))))
    diffs=[p["key"] for p in proof if not all(p[f] for f in ("original_binka_ok","original_wav_ok","paths_match","codec_match"))]
    result=dict(steam_appid="4150720",installed_build=before,source_build=records["source_build"],
                directory=PREFIX,installed_count=len(current),modeled_count=len(original),
                added=sorted(set(current)-set(original)),removed=sorted(set(original)-set(current)),
                differences=diffs,identical_binka=sum(p["codec_match"] for p in proof),
                matching_object_paths=sum(p["paths_match"] for p in proof),
                source_binka_rehashed=sum(p["original_binka_ok"] for p in proof),
                source_wav_rehashed=sum(p["original_wav_ok"] for p in proof),
                covered="Original BINKA stream without decode vs installed BINKA stream. Existing WAVs independently rehashed; no new WAV decode.",
                hashes={"usmap":sha(mapping),"oodle":sha(oodle),"prosody":sha(catalog),"current":sha(source),
                        "prior_decoder_manifest":sha(old),"current_index":sha(INDEX/"paths.txt")})
    result["ok"]=not (diffs or result["added"] or result["removed"])
    (OUT/"comparison.jsonl").write_text("".join(json.dumps(p)+"\n" for p in proof),"utf8")
    (OUT/"summary.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
    print(json.dumps(result,ensure_ascii=False))
    if not result["ok"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
