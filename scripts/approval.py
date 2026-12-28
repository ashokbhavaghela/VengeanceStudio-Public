"""Local tool progress and explicit desktop approval for final delivery."""
import subprocess
import sys

TOOLS = {
    'doctor': ('સિસ્ટમ તપાસ', 'રેન્ડર પહેલાં ઉપલબ્ધ સાધનો અને જગ્યા તપાસીએ જેથી અધવચ્ચે કામ ન અટકે.'),
    'inspect': ('મૂળ ફાઇલ', 'કદ, ફ્રેમ દર અને અવાજ તપાસીએ જેથી નિકાસનું માપ સાચું રહે.'),
    'scout': ('નમૂનો', 'હળવા નમૂનાથી દૃશ્ય પસંદ કરીએ જેથી મૂળ વિડિયો વારંવાર વાંચવો ન પડે.'),
    'story': ('વાર્તા', 'વાક્યનો અર્થ જાળવીને શરૂઆત અને કટનો ડ્રાફ્ટ બનાવીએ.'),
    'beats': ('સંગીતની લય', 'દૃશ્યોના કટ સંગીત સાથે મેળ ખાતા હોય તે માટે તાલ માપીએ.'),
    'sync': ('કેમેરાનો મેળ', 'બંને અવાજ સરખાવી સમયનો તફાવત શોધીએ.'),
    'capcut_reel': ('રીલનો ડ્રાફ્ટ', 'ફોનનું પગલું અને પરિણામ સ્પષ્ટ દેખાય તે માટે દૃશ્યોની યોજના બનાવીએ.'),
    'style': ('શૈલી', 'શૈલીની માહિતી તપાસીએ જેથી મૂળ ફૂટેજ પ્રમાણે લય પસંદ કરી શકાય.'),
    'transcribe': ('બોલાયેલા શબ્દો', 'કટ અને લખાણનો સમય સંવાદ સાથે મેળવવા સ્થાનિક શબ્દોની નોંધ બનાવીએ.'),
    'analyze_av': ('અવાજનું વિશ્લેષણ', 'અવાજ અને વિરામ માપીએ જેથી જરૂરી સંવાદ કપાઈ ન જાય.'),
    'analyze_video': ('દૃશ્યનું વિશ્લેષણ', 'ફ્રેમ બદલતાં ચહેરો કપાઈ ન જાય તે માટે દૃશ્યો તપાસીએ.'),
    'audio_prep': ('અવાજ', 'વાણી સ્પષ્ટ રહે તે માટે અવાજની આ ગોઠવણી અજમાવીએ.'),
    'caption_fx': ('કૅપ્શન', 'વાંચવામાં સરળ રહે તે માટે લખાણને બોલવાના સમય સાથે મેળવીએ.'),
    'gfx_render': ('ગ્રાફિક', 'જરૂરી માહિતી અલગ દેખાય તે માટે આ ગ્રાફિક તૈયાર કરીએ.'),
    'title_card': ('શીર્ષક', 'ફોન પર વાંચી શકાય તે તપાસવા શીર્ષકનું નમૂનું બનાવીએ.'),
}


def ask(step, advice, detail):
    if __package__:
        from scripts.decision_panel import current_panel
        panel = current_panel()
        if panel is not None:
            return panel.question(step, advice, detail)
    text = (f'{step}\n\nભલામણ — {advice}\n\n{detail}\n\n'
            'ફાઇનલ બનાવવી છે? ફેરફાર માટે અટકો અને ચેટમાં જણાવો.')
    try:
        result = subprocess.run([
            '/usr/bin/zenity', '--question', '--no-markup', '--default-cancel',
            '--title=Vengeance Studio', '--width=510',
            '--ok-label=ફાઇનલ બનાવો', '--cancel-label=અટકો', '--text=' + text,
        ])
    except OSError as exc:
        raise ValueError(f'{step} માટે મંજૂરીની વિન્ડો ખૂલી શકી નથી.') from exc
    if result.returncode != 0:
        raise ValueError(f'{step} માટે મંજૂરી મળી નથી. કામ અટક્યું.')


def tool(name):
    title, _ = TOOLS[name]
    print(f'Auto Edit · {title}', file=sys.stderr, flush=True)
