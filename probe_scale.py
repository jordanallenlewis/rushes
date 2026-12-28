import os,sys; os.environ.setdefault("RUSHES_LOOK_SET", os.environ.get("OUT","/srv/steward-scratch/other-systems/scenes"))
sys.path.insert(0,os.getcwd())
import numpy as np, cv2
from tests import look_scenes as C
from rushes.look import frames, shots
from rushes import style_reference as R
def why(a,b):
    orb=cv2.ORB_create(nfeatures=1000); ka,da=orb.detectAndCompute(a,None); kb,db=orb.detectAndCompute(b,None)
    m=cv2.BFMatcher(cv2.NORM_HAMMING,crossCheck=True).match(da,db)
    f,i=cv2.estimateAffinePartial2D(np.float32([ka[x.queryIdx].pt for x in m]),np.float32([kb[x.trainIdx].pt for x in m]),method=cv2.RANSAC,ransacReprojThreshold=3.0)
    n=int(i.sum()); return len(ka),len(kb),len(m),n,round(n/len(m),3),round(float(np.hypot(f[0,0],f[1,0])),3)
print("limits",R.MIN_INLIERS,R.MIN_INLIER_SHARE, cv2.__version__)
for name in sys.argv[1:] or ["step-big-numpy-a","step-big-ffmpeg-a","step-big-numpy-b","step-mid-numpy-a"]:
    s=next(x for x in C.TUNE if x.name==name); v=frames.Video.open(C.make(s)); got=shots.read(v); print(name,"cuts",got.cuts,"steps",got.steps)
    v=frames.Video.open(C.make(s)); wide=v.size[0]/v.size[1]; size=round((shots.AREA*wide)**.5/2)*2, round((shots.AREA/wide)**.5/2)*2
    a=shots._live(np.stack(list(v.each(0,s.seconds,None,size,gray=True)))); fps=v.fps
    for t in got.cuts:
        i=round(t*fps); print("  ",t,[why(a[i-d],a[min(len(a)-1,i+e)]) for d,e in ((1,1),(1,0),(2,2),(3,3),(2,1),(1,3))])
