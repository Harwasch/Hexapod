from pathlib import Path
import os, sys, shutil, subprocess
work=Path.cwd()/'.swift-scratch/join-sweep'
work.mkdir(parents=True,exist_ok=True)
for item in ('Sources','Tests'):shutil.copytree(item,work/item,dirs_exist_ok=True)
shutil.copy('Package.swift',work)
os.chdir(work)
names=[]
base=Path('Sources/DroneKit')
sources={p:p.read_text() for p in [base/(n+'.swift') for n in ['FlightGuard','ReadingBounds','CameraTravel','Seams']]}
def edit(name,expr,broken):
 names.append(name)
 key,=[p for p,s in sources.items() if expr in s]
 assert sources[key].count(expr)==1,(name,expr)
 sources[key]=sources[key].replace(expr,broken.replace('@','sweepMutation == "'+name+'"'))
def change(name,expr,broken):
 edit(name,expr,'(@ ? ('+broken+') : ('+expr+'))')
change('speedOverlap','(delta * delta).sum() <= (growth + radius) * (growth + radius)','true')
change('speedBias','visual.map(packet.residual)','visual.map { $0 - packet.centre }')
edit('latched','failed = false\n      return unproved()','failed = @\n      return unproved()')
change('heightMotion','0.1 + min(0.1, 2 * pose.error)','1.0')
change('yawMotion','abs(yawResidual) <= 0.15','true')
edit('satellite','groundSpeed.z) <= 0.35','groundSpeed.z) <= (@ ? 2 : 0.35)')
edit('unproved','if !clean { failed = true }','if !clean { failed = !(@) }')
change('recover','time - start >= 0.5','time - start >= 0.25')
edit('recoverVelocity','guard clean, velocity != nil','guard clean, (@ || velocity != nil)')
edit('recoverClean','guard clean, (sweepMutation','guard (@ || clean), (sweepMutation')
change('skewLower','delta - latency + 0.055','delta + 0.055')
change('skewUpper','delta - 0.025 + 0.085','delta - 0.025')
change('skewDelay','max(delay, skew)','0')
edit('allowHeight','localized = bias.accepts(motion: t.receivedAt, fix: pose.time,\n        height: excess(heightResidual, readings.heightError)','localized = bias.accepts(motion: t.receivedAt, fix: pose.time,\n        height: @ ? heightResidual : excess(heightResidual, readings.heightError)')
edit('allowYaw','yaw: excess(yawResidual, 2 * readings.angleError),\n','yaw: @ ? yawResidual : excess(yawResidual, 2 * readings.angleError),\n')
change('sustained','proved >= 2','false')
change('integral','x * (proved - old)','0')
change('directional','x * previous <= 0','x == 0')
change('cameraIntegral','(speed + last.speed) * (dt / 2)','(speed + last.speed) * 0')
edit('cameraTravel','&& travelOK','&& (@ || travelOK)')
change('cameraTime','pose.time - first.time >= 2','pose.time - first.time >= 6')
change('turnAge','(profile.fullStick?.turn ?? 0) * (radioAge + fixAge)','0')
change('step','Observations.linearStep / 2','0.0')
change('angle','Observations.angleStep / 2','0.0')
change('latency','0.040 + 0.015 + 0.22 + 0.10','0.055')
change('pressure','halfStep + pressure','halfStep')
edit('scale','var scale = 0.09','var scale = @ ? 0.0 : 0.09')
edit('residual','var speedBias = 0.025 + 0.015','var speedBias = @ ? 0.0 : 0.025 + 0.015')
change('gain','centre - MotionVector(repeating: halfWidth)','lo')
change('speedRadius','(growth + radius) * (growth + radius)','radius * radius')
edit('launch','launchError + pose.positionBound(age: 0)','(@ ? 0 : launchError) + pose.positionBound(age: 0)')
edit('position','launchError) + pose.positionBound(age: 0)','launchError) + (@ ? 0 : pose.positionBound(age: 0))')
edit('radioAge','readings.climbLimit(profile) * (radioAge + fixAge)','readings.climbLimit(profile) * ((@ ? 0 : radioAge) + fixAge)')
edit('fixAge','radioAge) + fixAge)','radioAge) + (@ ? 0 : fixAge))')
change('height','abs(heightResidual) <= verticalError','true')
change('yaw','abs(yawResidual) <= yawError','true')
change('response','age / 0.16','age / 1.6')
change('naive','wind * age + (driftBound + wind) * (0.35 + age + speed / braking)','0.5 * wind * 0.35 * 0.35 + driftBound * (0.35 + age + speed / braking)')
change('momentum','max(momentum, speed)','speed')
change('buffer','proofRadius(distance) + 0.08','proofRadius(distance) + 0.04')
edit('proof','min(speed, cap) : cap','(@ ? cap : min(speed, cap)) : cap')
edit('hardware','profile.simulated && seeking == nil','(@ || profile.simulated) && seeking == nil')
change('confidence','min(cap, probe / pose.confidence)','probe / pose.confidence')
edit('shorten','for _ in 0..<14','for _ in 0..<(@ ? 0 : 14)')
edit('reserveSweep','margin + reserveForRounding)\n    let launching','margin + (@ ? 0 : reserveForRounding))\n    let launching')
edit('reserveShaft','profile.halfExtents.length + margin + reserveForRounding','profile.halfExtents.length + margin + (@ ? 0 : reserveForRounding)')
for p,s in sources.items():p.write_text(s)
with (base/'FlightGuard.swift').open('a') as f:f.write('\nlet sweepMutation = ProcessInfo.processInfo.environment["SWEEP_MUTATION"] ?? ""\n')
if 'prep' in sys.argv: print(len(names));sys.exit()
cmd=['swift','test','--jobs','4','--disable-sandbox','--no-parallel','--scratch-path',str(work/'.swift-scratch/DroneKit')]
survivors=[]
for name in ['control']+names:
 if len(sys.argv)>1 and name!='control' and name not in sys.argv[1:]: continue
 log=work/(name+'.log')
 group='rounded|cameraTravel'
 if name in ['naive','momentum','buffer','proof','hardware','confidence','shorten']:group='boxProbe|boxTerms|boxLasting|boxReal'
 if name=='control':group+='|box'
 with log.open('w') as out:
  result=subprocess.run(cmd+['--filter',group],stdout=out,stderr=subprocess.STDOUT,env={**os.environ,'SWEEP_MUTATION':name})
 if name=='control':
  print('control',result.returncode,log.read_text()[-400:],flush=True)
  assert not result.returncode and 'roundedWitnessChargesAWholeDisagreement() passed' in log.read_text()
  cmd.append('--skip-build')
  continue
 fails=[line for line in log.read_text().splitlines() if 'recorded an issue' in line]
 if not result.returncode or not fails:survivors.append(name)
 print(name, 'KILLED' if fails else 'SURVIVED' if not result.returncode else 'BUILD ERROR',fails[0][:94] if fails else '',flush=True)
print('survivors',survivors,flush=True)
sys.exit(bool(survivors))
