"""Build one set of mutations once, then run one process per mutation."""
import glob, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

def run(work, variable, names, tests, witness, missing, covered={}):
 """tests(name) is the filter, witness a test the control must have passed.
 covered maps a check that another one doubles to the mutation without both."""
 unknown=[n for n in sys.argv[1:] if n not in names]
 if unknown: sys.exit(f'no such mutation: {unknown}')
 picked=sys.argv[1:] or names
 scratch=work/'.swift-scratch/DroneKit'
 log=work/'control.log'
 with log.open('w') as out:
  built=subprocess.run(['swift','test','-c','release','--jobs','4','--disable-sandbox','--no-parallel',
   '--scratch-path',str(scratch),'--filter',tests('control')],stdout=out,stderr=subprocess.STDOUT)
 print('control',built.returncode,log.read_text()[-400:],flush=True)
 if built.returncode: sys.exit('control failed')
 if witness+' passed' not in log.read_text(): missing.append('control '+witness)
 binary=glob.glob(str(scratch/'release/*PackageTests.xctest'))[0]
 def fly(name):
  log=work/(name+'.log')
  with log.open('w') as out:
   try: code=subprocess.run([binary,'--testing-library','swift-testing','--no-parallel','--filter',tests(name)],
    stdout=out,stderr=subprocess.STDOUT,env={**os.environ,variable:name},timeout=900).returncode
   except subprocess.TimeoutExpired: code='hung'
  text=log.read_text()
  fails=[line for line in text.splitlines() if 'recorded an issue' in line]
  # A crash or a hang is red too, but say so. No test at all is an error.
  if code=='hung': verdict='HUNG'
  elif 'Test run with' not in text and not code or 'Test run with 0 tests' in text: verdict='NO TESTS'
  elif code and fails: verdict='KILLED'
  elif code: verdict='CRASHED'
  else: verdict='SURVIVED'
  print(name,verdict,fails[0][:110] if fails else '',flush=True)
  return name,verdict
 with ThreadPoolExecutor(int(os.environ.get('MUTATION_JOBS','4'))) as pool: results=dict(pool.map(fly,picked))
 left=[n for n,v in results.items() if v in ('SURVIVED','NO TESTS')]
 survivors=[n for n in left if n not in covered or covered[n] in left]
 print(len(results),'flown, survivors',survivors,'not found',missing,flush=True)
 sys.exit(bool(survivors or missing))
