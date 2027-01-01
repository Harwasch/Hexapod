from pathlib import Path
import subprocess, shutil, os, sys
base = Path.cwd()
work = base/'.swift-scratch/join-original'
work.mkdir(parents=True,exist_ok=True)
for subdir in ('Tests','Sources'): shutil.copytree(subdir,work/subdir,dirs_exist_ok=True)
shutil.copy('Package.swift',work)
os.chdir(work)
guard=Path('Sources/DroneKit/FlightGuard.swift')
s=guard.read_text()
names=[]
def swap(expr,**cases):
 global s
 assert s.count(expr)==1,expr
 x=expr
 for name,mutation in cases.items():
  names.append(name)
  x=f'(mutant == "{name}" ? ({mutation}) : ({x}))'
 s=s.replace(expr,x)
swap('routeCost ?? 0',infinite_missing='Double.infinity',ignore_detours='0.0')
swap('(home - position).length / returnSpeed',ignore_direct='0.0')
swap('seconds <= reserve + budget',direct_boundary='seconds < reserve + budget')
swap('routeCost == nil && seeking == nil',fly_without_route='false')
swap('routeCost == nil && seeking == nil',latch_explorer='routeCost == nil && seeking == nil && !wantsPad')
swap('cost.isFinite, cost >= 0'.split(',')[0],infinite_route='true')
swap('cost >= 0',invalid_route='true')
swap('clear || vouched || person || emergency',no_guard='true',no_press='clear || emergency',no_emergency='clear || vouched || person',no_clear='vouched || person || emergency',expired_retry='clear || lastLand.isFinite || person || emergency')
swap('time - lostSince >= 2',no_stale='time - lostSince > 2',instant_stale='true')
swap('down || supervised',no_recovery='down',ignore_motion='down || tracked',ignore_pose='down || (validFlight && tracked)')
swap('mandatory || unattended',ignore_aircraft='unattended',ignore_attachment='mandatory')
swap('exhaustion <= time + reserve',ignore_depletion='false',late_reserve='exhaustion < time + reserve',round_reserve='exhaustion - time <= reserve')
swap('time - appAt >= 3',skip_silent='time - appAt > 3')
swap('running && clock() - appAt >= 3',skip_resume='running && clock() - appAt >= 3 && decision?.landing != true')
swap('fresh(seen)',expired_ground='fresh(seen, 1)')
for name,before,after in [
 ('no_motion_check','guard motion, !needsVisualLock','guard motion || mutant == "no_motion_check", !needsVisualLock'),
 ('no_sticky','    if let forced {','    if mutant == "no_sticky" { emergency = false }\n    if let forced {'),
 ('forget_help','helpReason: .noWayHome','helpReason: mutant == "forget_help" ? nil : .noWayHome'),
 ('silent_blind','else if !clear && !vouched { decision.helpReason = .landingSiteUnverified }','else if !clear && !vouched && mutant != "silent_blind" { decision.helpReason = .landingSiteUnverified }'),
 ]:
 assert s.count(before)==1,before
 names.append(name)
 s=s.replace(before,after)
s+='\nprivate let mutant = ProcessInfo.processInfo.environment["GUARD_MUTATION"] ?? ""\n'
guard.write_text(s)
if 'prep' in sys.argv: print(len(names));sys.exit()
cmd = ['swift','test','--jobs','4','--disable-sandbox','--no-parallel','--scratch-path',str(work/'.swift-scratch/DroneKit')]
cmd += ['--filter', 'missingRoute|noRouteCannot|returnCost|ordinaryRetry|everyHold|takeOffTimeoutWith|badWishIs|contradictoryRadio|resumedUpdate|reviewRouteTime|routeCostAnd|airborneAttachment|randomizedLanding|staleAndHostile|reviewLateStop|overrideRequires|stopWins|cameraLoss|aCameraOutage|missingRoute|pictureMode|routeSafety|badWish|climbDisagreement|lostBudget']
survivors=[]
for name in ['control']+names:
 if len(sys.argv)>1 and name!='control' and name not in sys.argv[1:]:continue
 log=work/(name+'.log')
 with log.open('w') as out: result=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT,env={**os.environ,'GUARD_MUTATION':name})
 if name=='control':
  print('control',result.returncode,log.read_text()[-600:],flush=True)
  assert not result.returncode and 'reviewRouteTime() passed' in log.read_text()
  cmd.append('--skip-build')
  continue
 fails=[line for line in log.read_text().splitlines() if 'recorded an issue' in line]
 if not result.returncode or not fails: survivors.append(name)
 print(name, 'KILLED' if fails else 'SURVIVED' if not result.returncode else 'BUILD ERROR',fails[0][:110] if fails else '',flush=True)
print('survivors',survivors,flush=True)
sys.exit(bool(survivors))
