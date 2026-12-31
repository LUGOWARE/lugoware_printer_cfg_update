"""Read-only monitor for a single confirmed tool test. No printer commands."""
import http.client
import json
import os
import sys
import time

QUERY = ('/printer/objects/query?webhooks=state'
         '&lugo_diagnostics=active,kind,tool_run_id,tool_watch_seq')


def sample(run_id, port=7125):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=.8)
    try:
        conn.request('GET', QUERY)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError('status')
        s = json.loads(response.read(65536))['result']['status']
        d = s['lugo_diagnostics']
        seq = d['tool_watch_seq']
        if (s['webhooks']['state'] != 'ready' or d['active'] is not True
                or d['kind'] != 'toolchange' or d['tool_run_id'] != run_id
                or type(seq) is not int or seq < 0):
            raise ValueError('run')
        return seq
    finally:
        conn.close()


def monitor(parent, run_id, port=7125):
    while os.getppid() == parent:
        start = time.monotonic()
        try:
            seq = sample(run_id, port)
        except (OSError, http.client.HTTPException):
            # No heartbeat on errors. Only the host decides expiry.
            time.sleep(.25)
            continue
        except (KeyError, ValueError, TypeError):
            return
        if time.monotonic() - start < 1.:
            print(seq, start, flush=True)
        time.sleep(.75)


if __name__ == '__main__':
    monitor(int(sys.argv[1]), sys.argv[2])
