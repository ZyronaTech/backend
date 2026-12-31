import hashlib, cv2
def quality(p):
    g=cv2.imread(p,0)
    return g is not None and g.mean()>35 and cv2.Laplacian(g,cv2.CV_64F).var()>40
def sha256(p):
    with open(p,"rb") as f: return hashlib.sha256(f.read()).hexdigest()
def dhash(p):
    s=cv2.resize(cv2.imread(p,0),(9,8))
    return "%016x"%int("".join("1" if b else "0" for b in (s[:,1:]>s[:,:-1]).flatten()),2)
def distance(a,b): return bin(int(a,16)^int(b,16)).count("1")
def same_place(a,b):
    orb=cv2.ORB_create(1500)
    x=orb.detectAndCompute(cv2.imread(a,0),None)[1]
    y=orb.detectAndCompute(cv2.imread(b,0),None)[1]
    if x is None or y is None: return False
    return len([m for m in cv2.BFMatcher(cv2.NORM_HAMMING,crossCheck=True).match(x,y) if m.distance<50])>=25
def chain(prev,event): return hashlib.sha256((prev+event).encode()).hexdigest()
