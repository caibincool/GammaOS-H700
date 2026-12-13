"""为旧版 FreeDeck 首启提供拼音安装及注册的回退路径。"""
from base64 import b64encode
from pathlib import Path
import re
from textwrap import wrap


PINYIN_APK = Path(__file__).resolve().parents[2] / 'FreeDeck/firmware/profiles/rg34xxsp/config/H700-Pinyin-Android13.apk'


def configure_pinyin(script):
    if 'com.h700.input.pinyin' in script:
        return script
    anchors = list(re.finditer(r'(?m)^if \[ -f "\$STATE/complete" \] && ', script))
    if len(anchors) != 1:
        raise ValueError('无法定位 FreeDeck 首启完成检查')
    payload = '\n'.join(wrap(b64encode(PINYIN_APK.read_bytes()).decode('ascii'), 96))
    block = '''if [ ! -f "$STATE/pinyin-ime-v2.done" ]; then
    if ! pm path --user 0 com.h700.input.pinyin | grep -q '^package:'; then
        pinyin_apk="$STAGE/h700-pinyin.apk"
        if base64 -d > "$pinyin_apk" <<'H700_PINYIN_APK'
'''+payload+'''
H700_PINYIN_APK
        then
            chmod 0644 "$pinyin_apk" && pm install --user 0 -r "$pinyin_apk" || true
        fi
        rm -f "$pinyin_apk"
    fi
    for attempt in 1 2 3 4 5; do
        pinyin_ime=$(ime list -a -s | grep '^com\\.h700\\.input\\.pinyin/' | head -n 1)
        if [ -n "$pinyin_ime" ] && ime enable --user 0 "$pinyin_ime" && ime set --user 0 "$pinyin_ime"; then
            touch "$STATE/pinyin-ime-v2.done"
            break
        fi
        sleep 1
    done
fi

'''
    index=anchors[0].start()
    return script[:index]+block+script[index:]
