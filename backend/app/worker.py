"""Durable local worker. Run one worker process for the MVP."""
import argparse
import os
import time
from pathlib import Path
from .db import ROOT,Store
from .processing import Processing
from .workflows import SqliteSaver,compile_graph,run_claimed

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path(os.environ.get("OCRIA_STORAGE",str(ROOT/"storage"))))
    parser.add_argument("--once",action="store_true")
    parser.add_argument("--recover-stopped-worker",action="store_true",help="Only when every other worker has stopped")
    args=parser.parse_args()
    store=Store(args.root)
    if args.recover_stopped_worker:
        print("Recovered jobs:",store.recover_stopped_worker(),flush=True)
    with SqliteSaver.from_conn_string(str(store.checkpoints)) as saver:
        graph=compile_graph(store,Processing(store),saver)
        print("OCRia local worker ready",flush=True)
        try:
            while True:
                job=store.claim()
                if job:
                    result=run_claimed(graph,store,job)
                    print(job["id"],result["status"],result.get("error_code") or "",flush=True)
                elif not args.once:
                    time.sleep(.5)
                if args.once:
                    return
        except KeyboardInterrupt:
            print("Worker stopped. If interrupted while running, recover after all workers stop.",flush=True)

if __name__=="__main__":
    main()
