"""Run native tests against the Phase 5 test database and a loopback dashboard."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request
from common import ROOT, OUT, DSN, API, FERNET, save

def main():
    backend=ROOT/"webhook-relay"
    front=ROOT/"frontend"
    env=dict(os.environ,DATABASE_URL=DSN.replace("postgresql:","postgresql+psycopg:").replace("/phase5?","/phase5_tests?"),
             REDIS_URL="redis://127.0.0.1:56385/9",APP_ENV="test",ALLOW_LOCAL_RECEIVER="false",SMTP_HOST="",
             FERNET_KEY=FERNET.decode(),JWT_SECRET="phase5-fixture-for-regression-only-0123456789",
             VITE_API_URL="/api",BACKEND_PROXY_URL=API,PLAYWRIGHT_BASE_URL="http://127.0.0.1:18526",
             PLAYWRIGHT_CHANNEL="chrome",PLAYWRIGHT_JSON_OUTPUT_NAME=str(OUT/"browser.json"))
    env["TEST_DATABASE_URL"]=env["DATABASE_URL"]
    checks={}
    def run(name,cmd,cwd):
        with (OUT/(name+".log")).open("w",encoding="utf8") as log:
            p=subprocess.run(cmd,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT)
        checks[name]=p.returncode
        save("checks.json",checks)
        if p.returncode: raise RuntimeError(name)
    run("fresh-migrations",[sys.executable,"-m","alembic","upgrade","head"],backend)
    run("backend",[sys.executable,"-m","pytest","-q","--junitxml="+str(OUT/"backend.xml")],backend)
    node=shutil.which("node")
    run("frontend",[node,"node_modules/vitest/vitest.mjs","run","--maxWorkers=2","--minWorkers=1","--reporter=junit","--outputFile="+str(OUT/"frontend.xml")],front)
    run("frontend-build",[shutil.which("npm.cmd") or "npm","run","build"],front)
    vite=subprocess.Popen([node,"node_modules/vite/bin/vite.js","--host","127.0.0.1","--port","18526","--strictPort"],cwd=front,env=env,stdout=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                with urllib.request.urlopen(env["PLAYWRIGHT_BASE_URL"],timeout=1): break
            except OSError: time.sleep(.2)
        run("browser",[node,"node_modules/@playwright/test/cli.js","test","--reporter=json"],front)
    finally:
        vite.terminate()
        vite.wait(10)
if __name__=="__main__": main()
