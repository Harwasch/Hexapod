from pathlib import Path
import flights
import subprocess, shutil, os, sys
base = Path.cwd()
work = base/'.swift-scratch/join-original'
work.mkdir(parents=True,exist_ok=True)
for subdir in ('Tests','Sources'): shutil.copytree(subdir,work/subdir,dirs_exist_ok=True)
shutil.copy('Package.swift',work)
os.chdir(work)
guard=Path('Sources/DroneKit/FlightGuard.swift')
s=guard.read_text()
# A mutation whose text is gone fails by its own name. The others still run.
missing=[]
class Names(list):
 gone=None
 def append(self,name):
  if Names.gone is not None:
   missing.append(name)
   print(name,'TEXT NOT FOUND',Names.gone[:90],flush=True)
   Names.gone=None
  else: super().append(name)
names=Names()
def swap(expr,**cases):
 global s
 x=expr
 found=s.count(expr)==1
 for name,mutation in cases.items():
  if not found: Names.gone=expr
  names.append(name)
  x=f'(mutant == "{name}" ? ({mutation}) : ({x}))'
 if found: s=s.replace(expr,x)
swap('routeCost ?? 0',infinite_missing='Double.infinity',ignore_detours='0.0')
swap('(home - position).length / returnSpeed',ignore_direct='0.0')
swap('seconds <= reserve + budget',direct_boundary='seconds < reserve + budget')
swap('routeCost == nil && wanted == nil',fly_without_route='false')
swap('routeCost == nil && wanted == nil',latch_explorer='routeCost == nil && wanted == nil && !wantsPad')
swap('cost.isFinite, cost >= 0'.split(',')[0],infinite_route='true')
swap('cost >= 0',invalid_route='true')
swap('clear || vouched || person || (emergency && (below == nil || mustLand))',no_guard='true',no_press='clear || emergency',no_emergency='clear || vouched || person',no_clear='vouched || person || emergency',expired_retry='clear || lastLand.isFinite || person || emergency')
swap('time - lostSince >= 2',no_stale='time - lostSince > 2',instant_stale='true')
swap('down || supervised',no_recovery='down',ignore_motion='down || tracked',ignore_pose='down || (validFlight && tracked)')
swap('mandatory || unattended',ignore_aircraft='unattended',ignore_attachment='mandatory')
swap('exhaustion <= time + reserve',ignore_depletion='false',late_reserve='exhaustion < time + reserve',round_reserve='exhaustion - time <= reserve')
swap('time - appAt >= 3',skip_silent='time - appAt > 3')
swap('running && clock() - appAt >= 3',skip_resume='running && clock() - appAt >= 3 && decision?.landing != true')
swap('fresh(seen)',expired_ground='fresh(seen, 1)')
for name,before,after in [
 ('no_motion_check','guard motion, !needsVisualLock','guard motion || mutant == "no_motion_check", !needsVisualLock'),
 ('both_boundaries','seconds <= reserve + minimumBudget','(mutant == "both_boundaries" ? seconds < reserve + minimumBudget : seconds <= reserve + minimumBudget)'),
 ('no_sticky','    if let forced {','    if mutant == "no_sticky" { emergency = false }\n    if let forced {'),
 ('forget_help','helpReason: .noWayHome','helpReason: mutant == "forget_help" ? nil : .noWayHome'),
 ('silent_blind','else if !clear && !vouched { decision.helpReason = .landingSiteUnverified }','else if !clear && !vouched && mutant != "silent_blind" { decision.helpReason = .landingSiteUnverified }'),
 ]:
 if s.count(before)==1: s=s.replace(before,after)
 else: Names.gone=before
 names.append(name)
# direct_boundary alone survives: the check of the plain distance a few lines up
# asks the same question with <=. Both must go before the test turns red.
both='["direct_boundary", "both_boundaries"].contains(mutant)'
s=s.replace('mutant == "direct_boundary"',both)
covered={'direct_boundary':'both_boundaries'}
s+='\nprivate let mutant = ProcessInfo.processInfo.environment["GUARD_MUTATION"] ?? ""\n'
guard.write_text(s)
if 'prep' in sys.argv: print(len(names),'not found',missing);sys.exit(bool(missing))
tests='missingRoute|noRouteCannot|returnCost|ordinaryRetry|everyHold|takeOffTimeoutWith|badWishIs|contradictoryRadio|resumedUpdate|reviewRouteTime|routeCostAnd|airborneAttachment|randomizedLanding|staleAndHostile|reviewLateStop|overrideRequires|stopWins|cameraLoss|aCameraOutage|missingRoute|pictureMode|routeSafety|badWish|climbDisagreement|lostBudget'
flights.run(work,'GUARD_MUTATION',names,lambda name:tests,'reviewRouteTime()',missing,covered)
