"""Append-only event log. The console rebuilds everything it shows from it."""
import json
import os
import threading
import time


class Store:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "events.jsonl")
        self.lock = threading.Lock()
        self.events = []
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:  # a line cut short by a crash is dropped, the rest still loads
                        self.events.append(json.loads(line))
                    except ValueError:
                        pass
        self.seq = self.events[-1]["seq"] if self.events else 0
        torn = False
        if os.path.exists(self.path) and os.path.getsize(self.path):
            with open(self.path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                torn = f.read(1) != b"\n"
        self.fh = open(self.path, "a", encoding="utf-8")
        if torn:  # end the torn line, or the next event would be glued to it and lost
            self.fh.write("\n")
            self.fh.flush()

    def emit(self, type_, **fields):
        with self.lock:
            self.seq += 1
            ev = {"seq": self.seq, "ts": round(time.time(), 2), "type": type_, **fields}
            self.events.append(ev)
            self.fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
            self.fh.flush()
            return ev

    def since(self, n):
        with self.lock:
            return [e for e in self.events if e["seq"] > n]

    def close(self):
        self.fh.close()
