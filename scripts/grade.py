"""Bounded SDR corrections. Apply before titles so brand and caption colors stay intact."""
from pathlib import Path
import re
from studio import check

LOOKS = {
    'natural': {},
    'warm': dict(contrast=1.045,saturation=1.09,midtones=[.045,.005,-.035]),
    'cool': dict(saturation=.95,shadows=[-.04,.015,.06],highlights=[.02,0,-.02]),
    'film': dict(contrast=1.06,saturation=.91,shadows=[-.045,.025,.04],
                 highlights=[.055,.015,-.035],curve='soft'),
    'mono': dict(saturation=0,contrast=1.09,curve='contrast'),
}
CURVES = {'soft':'0/0.035 0.25/0.24 0.75/0.78 1/0.97',
          'contrast':'0/0 0.25/0.20 0.75/0.80 1/1'}


def grade_chain(spec, assets):
    check(isinstance(spec,dict),'grade must be an object')
    name = spec.get('look','natural')
    check(name in LOOKS,'Unknown SDR look')
    cfg = {**LOOKS[name],**spec}
    bands = {'shadows':'s','midtones':'m','highlights':'h'}
    levels = dict(brightness=(-.5,.5),contrast=(.2,2),gamma=(.3,3),saturation=(0,3))
    check(set(cfg)<=set(levels)|set(bands)|{'look','lut','curve'},'Unknown grade parameter')
    filters = []
    eq = []
    for key,(minimum,maximum) in levels.items():
        if key in cfg:
            value = float(cfg[key])
            check(minimum<=value<=maximum,f'Invalid {key}')
            eq.append(f'{key}={value}')
    if eq:
        filters.append('eq='+':'.join(eq))
    balance = []
    for key,suffix in bands.items():
        if key in cfg:
            check(len(cfg[key])==3,'Expected three RGB adjustments')
            for channel,num in zip('rgb',cfg[key]):
                check(-1<=float(num)<=1,'RGB adjustment outside -1 to 1')
                balance.append(f'{channel}{suffix}={float(num)}')
    if balance:
        filters.append('colorbalance='+':'.join(balance))
    if 'curve' in cfg:
        check(cfg['curve'] in CURVES,'Unknown tone curve')
        filters.append("curves=all='"+CURVES[cfg['curve']]+"'")
    if 'lut' in cfg:
        filename = cfg['lut']
        check(re.fullmatch(r'[a-zA-Z0-9_-]+\.cube',filename),'Use a .cube filename in assets/luts')
        path = Path('assets/luts')/filename
        check(path.is_file() and not path.is_symlink() and path.resolve()==Path.cwd()/path
              and path.stat().st_size<=32*1024**2,'Check local LUT file')
        assets.append(path.resolve())
        filters.append(f'lut3d=file={path}:interp=tetrahedral')
    return ','.join(filters)
