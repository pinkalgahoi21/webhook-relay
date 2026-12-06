"""Targeted backend checks against the dedicated, disposable 5E test database."""
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from common import FERNET, ROOT

out=ROOT/"benchmarks/results/phase5e"
backend=ROOT/"webhook-relay"
pins=dict(re.findall(r"^([\w-]+)(?:\[.*?\])?==([^\s]+)",(backend/"requirements.txt").read_text(),re.M))
versions={k:importlib.metadata.version(k) for k in pins}
assert versions==pins
(out/"test-versions.json").write_text(json.dumps(versions,indent=2))
dsn="postgresql+psycopg://phase5:fixture@127.0.0.1:55486/phase5e_tests"
env=dict(os.environ,APP_ENV="test",TEST_DATABASE_URL=dsn,DATABASE_URL=dsn,REDIS_URL="redis://127.0.0.1:56386/9",
         ALLOW_LOCAL_RECEIVER="false",SMTP_HOST="",FERNET_KEY=FERNET.decode(),JWT_SECRET="synthetic-phase-five-regression-only")
files=("claim_fencing","worker_deadline","resource_limits","signature_v2","transport","tenant_isolation",
       "ingestion","retry","ops","health","config","deployment_regressions")
with (out/"regression.log").open("w") as log:
    for args in (["-m","alembic","upgrade","head"],["-m","pytest","-q","--junitxml="+str(out/"regression.xml"),
                 *["tests/test_"+name+".py" for name in files]]):
        subprocess.run([sys.executable,*args],env=env,cwd=backend,stdout=log,stderr=subprocess.STDOUT,check=True)
