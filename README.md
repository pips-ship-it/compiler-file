# FileKit
One folder = the website + the conversion server.

Run locally:  docker build -t filekit . && docker run -p 8080:8080 filekit   ->  http://localhost:8080
Deploy:       push this folder to Render / Railway / Fly.io / any Docker host. Give it >= 2 GB RAM and set the
              upload limit of any proxy/CDN in front of it to >= 1 GB.
Without the server, index.html still works alone (browser-only mode, basic Word/Excel conversion).

## Handling traffic
Heavy conversions run in a queue: people wait their turn instead of being refused.
The server sizes itself to the machine (about 1.5 GB RAM per parallel job, never more than the CPU cores).
Check GET /api/health to see max_jobs, running and waiting. Tune with environment variables:

  MAX_JOBS     parallel conversions        (default: auto from RAM/CPU)
  MAX_QUEUE    people allowed to wait      (default 20; beyond that: "try again in a few minutes")
  QUEUE_WAIT   seconds one may wait        (default 300)
  PER_IP       files per visitor at once   (default 2)
  JOB_TIMEOUT  seconds per conversion      (default 900)

More traffic = a bigger machine (raise RAM/CPU; MAX_JOBS follows automatically).
Behind a proxy, make sure it sends X-Forwarded-For so the per-visitor limit sees real visitors.
Uploads/outputs live in /tmp only while converting and are deleted right after (a janitor also clears leftovers hourly).
Keep ~3 GB of free disk per parallel job for 1 GB files.

## Run without Docker (Windows / Mac / Linux, e.g. from VS Code)
1. Install Python 3.10+, LibreOffice (https://www.libreoffice.org) and Ghostscript (https://ghostscript.com) - Ghostscript is only needed for Compress PDF.
2. In a terminal inside this folder:  pip install -r requirements.txt   then   python app.py
3. Open http://localhost:8080   (check http://localhost:8080/api/health - it shows whether LibreOffice and Ghostscript were found)
