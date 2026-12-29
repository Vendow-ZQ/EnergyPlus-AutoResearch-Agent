"""Run translated matrix inputs on a host with graphics. Never modify a model package."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep, monotonic
import json
import subprocess
import re
import hashlib

PROJECT = Path(__file__).resolve().parents[3]
ROOT = PROJECT/'agent/workbench/shade-matrix'
EXE = PROJECT/'.tools/openstudio-3.11.0/EnergyPlus/energyplus'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def solve(case):
    config = json.loads((case/'ready.json').read_text())
    run = case/'simulation'
    weather = (case/config['epw']).resolve()
    if (not weather.is_relative_to(case) or weather.suffix != '.epw' or run.resolve() != run
            or digest(weather) != config['weather'] or digest(run/'in.idf') != config['idf']):
        raise ValueError(case)
    with (run/'solve.log').open('x') as log:
        print('start',case,flush=True)
        subprocess.run([EXE,'-w',weather,'in.idf'],cwd=run,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=7200)
    print('done',case,flush=True)


if __name__ == '__main__':
    pending = {}
    deadline = monotonic()+7200
    with ThreadPoolExecutor(4) as pool:
        while monotonic() < deadline:
            for path in sorted(ROOT.glob('*/*/ready.json')):
                case = path.parent
                if (case in pending or (case/'simulation/solve.log').exists()
                        or not re.fullmatch(r'r[456]/(base|shade-v1-(top|fins|box)-(400|600|800))',str(case.relative_to(ROOT)))):
                    continue
                pending[case] = pool.submit(solve,case)
            if len(list(ROOT.glob('*/*/simulation/solve.log'))) >= 30 or (ROOT/'closed').exists():
                break
            sleep(5)
        for f in pending.values():
            f.result()
