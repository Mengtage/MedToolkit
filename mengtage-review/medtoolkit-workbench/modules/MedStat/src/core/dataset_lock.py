"""Nonblocking dataset lock, shared by threads and local worker processes."""
import os
import time
from pathlib import Path

class DatasetBusy(Exception):
    pass

def acquire(folder):
    root=Path(folder);root.mkdir(parents=True,exist_ok=True)
    stream=open(root/'.dataset.lock','a+b')
    deadline=time.monotonic()+0.25
    while True:
        try:
            if os.name=='nt':
                import msvcrt
                if stream.seek(0,2)==0:stream.write(b'0');stream.flush()
                stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            return stream
        except OSError as error:
            if error.errno not in (11,13,35,36):
                stream.close();raise
            if time.monotonic()>=deadline:
                stream.close();raise DatasetBusy() from error
            time.sleep(0.01)


def release(stream):
    try:
        if os.name=='nt':
            import msvcrt
            stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
    finally:stream.close()
