import sys,os,runpy
from pathlib import Path
import shutil
sys.path.insert(0,str(Path('tools/drone/e2e').resolve()))
import compare
wire=compare.wire
def linked(root,ground):
 for module,name in [('DroneKit','Seams'),('DroneExplore','Volume')]:
  p=Path(os.environ['A'])/'base/apps/ios/Modules'/module/'Sources'/module/(name+'.swift')
  shutil.copyfile(p,root/module/(name+'.swift'))
 return wire(root,ground)
compare.wire=linked
runpy.run_path('tools/drone/e2e/batch.py',run_name='__main__')
