"""Durable local worker. Run one worker process for the MVP."""
import argparse
import logging
import logging.config
import os
import time
from pathlib import Path

logging.config.dictConfig({
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "agent": {"format": "%(asctime)s  %(levelname)-5s  %(message)s", "datefmt": "%H:%M:%S"}
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "agent", "stream": "ext://sys.stdout"}
    },
    "loggers": {
        "ocria": {"handlers": ["console"], "level": "DEBUG", "propagate": False},
    },
})
from .db import ROOT,Store
from .processing import Processing
from .locking import exclusive_worker
from .workflows import SqliteSaver,compile_graph,run_claimed



def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=Path(os.environ.get("OCRIA_STORAGE",str(ROOT/"storage"))))
    parser.add_argument("--once",action="store_true")
    parser.add_argument("--recover-stopped-worker",action="store_true",help="Compatibility flag; recovery is automatic under the exclusive worker lock")
    args=parser.parse_args()
    store=Store(args.root)
    with exclusive_worker(store.root/"worker.lock"), SqliteSaver.from_conn_string(str(store.checkpoints)) as saver:
        print("Recovered jobs:",store.recover_stopped_worker(),flush=True)
        graph=compile_graph(store,Processing(store),saver)
        print("OCRia local worker ready",flush=True)
        failed_backfill=set()
        try:
            while True:
                job=store.claim()
                if job:
                    result=run_claimed(graph,store,job)
                    print(job["id"],result["status"],result.get("error_code") or "",flush=True)
                elif not args.once:
                    from .agent_service import pending_automatic,execute
                    jid=pending_automatic(store,failed_backfill)
                    if jid:
                        try:
                            execute(store,jid,kind="automatic")
                            print(jid,"automatic enrichment complete",flush=True)
                        except Exception as exc:
                            failed_backfill.add(jid)
                            print(jid,"automatic enrichment deferred",type(exc).__name__,flush=True)
                    else:
                        time.sleep(.5)
                if args.once:
                    return
        except KeyboardInterrupt:
            print("Worker stopped. Stranded jobs will be recovered on next worker startup.",flush=True)

if __name__=="__main__":
    main()
