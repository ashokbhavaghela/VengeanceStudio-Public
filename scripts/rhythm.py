"""Small mono analysis windows, using the existing NumPy environment."""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np


def pcm(path, seconds, rate=8000):
    data = subprocess.check_output([
        'ffmpeg','-nostdin','-v','error','-threads','1','-protocol_whitelist','file',
        '-i',str(Path(path).resolve()),'-map','0:a:0','-t',str(seconds),'-ac','1',
        '-ar',str(rate),'-f','s16le','-'])
    x = np.frombuffer(data,dtype='<i2').astype(np.float32)
    if len(x)<rate//2 or x.std()<4:
        raise ValueError('Audio too short or quiet for reliable alignment')
    return x-x.mean()


def beats(x):
    """Spectral flux at 100 Hz, selecting local peaks near a periodic pulse."""
    window = np.hanning(256)
    x = np.pad(x,(128,128))
    frames = np.lib.stride_tricks.sliding_window_view(x,256)[::80]
    flux = []
    last = np.zeros(129)
    for start in range(0,len(frames),500):
        mag = np.log1p(abs(np.fft.rfft(frames[start:start+500]*window)))
        flux.extend(np.maximum(0,np.diff(mag,axis=0,prepend=last[None,:])).sum(axis=1))
        last = mag[-1]
    f = np.asarray(flux)
    f = np.maximum(0,f-np.convolve(f,np.ones(35)/35,mode='same'))
    peaks = np.flatnonzero((f>np.roll(f,1)) & (f>=np.roll(f,-1)) & (f>f.mean()+.45*f.std()))
    if len(peaks)<3:
        raise ValueError('No clear pulse detected')
    score = [np.dot(f[:-lag],f[lag:]) for lag in range(30,min(101,len(f)//2))]
    step = int(np.argmax(score))+30
    grid = np.bincount(peaks%step,weights=f[peaks],minlength=step)
    phase = int(np.argmax(grid+np.roll(grid,1)+np.roll(grid,-1)))
    aligned = []
    for t in range(phase,len(f),step):
        nearby = peaks[abs(peaks-t)<=min(10,step*.23)]
        if len(nearby):
            aligned.append(int(nearby[np.argmax(f[nearby])])/100)
    if len(aligned)<3:
        raise ValueError('Unstable rhythm. Choose cuts manually.')
    return {'bpm':round(6000/step,2),'beats':aligned}


def align(a,b,limit,rate=8000):
    """Positive lag means the same sound occurs later on camera B."""
    n = len(a)+len(b)-1
    size = 1 << (n-1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(b,size)*np.fft.rfft(a[::-1],size),size)[:n]
    bound = min(int(limit*rate),min(len(a),len(b))//2)
    lag = np.arange(-bound,bound+1)
    i,j = np.maximum(0,-lag),np.maximum(0,lag)
    count = np.minimum(len(a)-i,len(b)-j)
    def energy(x,start):
        s = np.r_[0,np.cumsum(x.astype(float)**2)]
        return s[start+count]-s[start]
    cc = corr[lag+len(a)-1]/np.maximum(1,np.sqrt(energy(a,i)*energy(b,j)))
    best = int(np.argmax(abs(cc)))
    offset = int(lag[best])
    rivals = abs(cc[abs(lag-offset)>rate*.04])
    strength = float(abs(cc[best]))
    if strength < .2 or (len(rivals) and strength < 1.12*rivals.max()):
        raise ValueError('Ambiguous sync. Use a common clap or set starts manually.')
    return dict(lag=round(offset/rate,6),correlation=round(strength,4),inverted=bool(cc[best]<0))


if __name__ == '__main__':
    try:
        mode,seconds,*paths = sys.argv[1:]
        x = pcm(paths[0],float(seconds))
        result = beats(x) if mode=='beats' else align(x,pcm(paths[1],float(seconds)),float(paths[2]))
        print(json.dumps(result))
    except (ValueError,subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
