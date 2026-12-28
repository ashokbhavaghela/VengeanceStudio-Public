# Vengeance Studio

લોકલ વિડિયો એડિટિંગ માટેનો ખાનગી સોર્સ બૅકઅપ. આ વર્ઝનમાં કોડ, ચેટની કાર્યપદ્ધતિ, ૧૪ સ્કિલ ગાઇડ, શીખેલી એડિટિંગ રીતો, રેફરન્સના વિશ્લેષણની નોંધો, પ્રીસેટ અને ટેસ્ટ છે.

## નવા લેપટોપ પર પાછું મેળવવું

1. GitHub પર પોતાના એકાઉન્ટમાં સાઇન ઇન કરીને **Code → Download ZIP** પસંદ કરો. ZIP ને નવા ફોલ્ડરમાં ખોલો. જૂના કામની ઉપર ન લખો.
2. Linux Mint અથવા Ubuntu ડેસ્કટૉપ પર આ ફોલ્ડર Codexમાં ખોલીને નીચેનો સંદેશ મોકલો.

> આ Vengeance Studio બૅકઅપમાંથી લોકલ સ્ટુડિયો ફરી ગોઠવો. README.md અને tools/VERSIONS.json વાંચો. sh restore.sh ચલાવી તપાસો. ખૂટતી જરૂરી ડિપેન્ડન્સી ઓળખો. મોટા ડાઉનલોડ પહેલાં કદ જણાવો. કોઈ મીડિયા અપલોડ કરશો નહીં. doctor અને skills તપાસીને શું તૈયાર છે તે ગુજરાતીમાં કહો.

3. મૂળ ક્લિપ્સ media/ માં અને વૈકલ્પિક રેફરન્સ references/ માં મૂકો. [PROMPT](PROMPT.md) લખીને શરૂઆત કરો. મળેલો EDIT બ્લૉક મોકલ્યા પછી પ્રિવ્યૂ ચકાસો. CHANGE અથવા FINAL પસંદ કરો. ફાઇનલ મંજૂરી ડેસ્કટૉપ પર જાતે આપો.

## Local recovery

Run `sh restore.sh` from the extracted folder. It creates empty working directories and checks the installation. It does not install packages, download files, render, approve or clean anything.

- Original environment: Linux Mint 22.3 / Ubuntu 24.04, system Python 3.12, FFmpeg and ffprobe with libx264, libass and AAC, Zenity, GTK 3, Python GI, Pango, Cairo, Pillow, Noto Gujarati and Devanagari fonts. See [START.md](START.md) and [UPGRADE.md](UPGRADE.md) for the workflow.
- [tools/VERSIONS.json](tools/VERSIONS.json) records the original Python environment, model URLs, checksums and Whisper revision. Recreate .venv with the listed packages for the vision tools. Build whisper.cpp at tools/whisper.cpp and place the verified model files in tools/models/ for local transcription and face detection. Use the original files from offline storage if available.
- Optional third-party integrations, model binaries, .venv, media, references, asset collections, working projects, private analysis, outputs and caches are excluded. Restore separately from your own storage. Some tests need those resources. Chat workflows require a compatible assistant.
- The original Codex installation checks for code changes daily at 21:00 local time. On a new computer, reconnect GitHub and configure the schedule and verified baseline separately. The local backup state is outside Git. Keep the repository private and review files before each upload. The learned style notes include reference names and timing data.
