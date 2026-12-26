"""Independently extract every member, verifying CRC, privacy and payload inventory."""
import argparse
import hashlib
from pathlib import Path
import zipfile
import sys
from tools.package_portable import manifest, size, SECRET


def verify(archive, target):
    expected = manifest()
    private = {p.encode() for value in (Path.home(), Path.cwd(), Path(sys.prefix))
               for p in (str(value),value.as_posix(),str(value).replace('\\','\\\\'))}
    remaining = set(expected)
    report = []
    total = 0
    target.mkdir(exist_ok=False, parents=True)
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            key = entry.filename.removeprefix('ChatBar/')
            if not entry.filename.startswith('ChatBar/') or key not in remaining:
                raise ValueError(entry.filename)
            remaining.remove(key)
            source = expected[key]
            if size(source) != entry.file_size:
                raise ValueError('Size mismatch '+key)
            path = target / entry.filename
            path.parent.mkdir(exist_ok=True, parents=True)
            total += entry.file_size
            digest = hashlib.sha256()
            tail = b''
            with z.open(entry) as src, path.open('xb') as dst:
                while buf := src.read(2*1024**2):
                    dst.write(buf)
                    digest.update(buf)
                    scan = tail + buf
                    tail = scan[-256:]
                    for prefix in (b'sk-', b'AQAAANCMnd8', b'"protected"', b'-----BEGIN '):
                        pos=scan.find(prefix)
                        while pos>=0:
                            if SECRET.match(scan, pos, pos+512):
                                raise ValueError('Potential credential in '+key)
                            pos=scan.find(prefix, pos+1)
                    if any(s in scan for s in private):
                        report.append(key)
            if isinstance(source,bytes):
                reference = hashlib.sha256(source).digest()
            else:
                with source.open('rb') as f:
                    reference = hashlib.file_digest(f,'sha256').digest()
            if digest.digest()!=reference:
                raise ValueError('Content mismatch '+key)
    if remaining:
        raise ValueError('Missing files '+str(len(remaining)))
    print('OK',len(expected),'files',total,'bytes. Local path matches',sorted(set(report))[:20])


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('archive',type=Path)
    cli.add_argument('target',type=Path)
    args=cli.parse_args()
    verify(args.archive,args.target)
