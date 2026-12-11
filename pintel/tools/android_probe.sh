#!/bin/bash
# Шаг 0 Android в PintelDiagnostics: что читается с телефона по проводу.
# Только чтение: ничего не ставит на телефон, ничего в нём не меняет.
# Запуск на маке:  bash android_probe.sh
# Нужен ADB (platform-tools Google). Если его нет — скрипт предложит скачать с сайта Google.
# Своё расположение ADB можно задать так:  PINTEL_ADB=/путь/к/adb bash android_probe.sh

set -u
STAMP=$(date +%Y-%m-%d_%H%M)
REPORT="$HOME/Desktop/проверка_Android_$STAMP.txt"
PKG=com.android.shell

say()  { printf '%s\n' "$*"; printf '%s\n' "$*" >> "$REPORT"; }
raw()  { printf '%s\n' "$*" >> "$REPORT"; }
line() { say "------------------------------------------------------------"; }

find_adb() {
  if [ -n "${PINTEL_ADB:-}" ] && [ -x "$PINTEL_ADB" ]; then printf '%s' "$PINTEL_ADB"; return; fi
  local c
  for c in "$(command -v adb 2>/dev/null)" "$HOME/pintel_adb/platform-tools/adb" \
           /opt/homebrew/bin/adb /usr/local/bin/adb "$HOME/Library/Android/sdk/platform-tools/adb"; do
    if [ -n "$c" ] && [ -x "$c" ]; then printf '%s' "$c"; return; fi
  done
}

install_adb() {
  echo "ADB на этом компьютере не найден." >&2
  echo "Можно скачать его с сайта Google (platform-tools, около 13 МБ) в папку $HOME/pintel_adb." >&2
  printf 'Скачать? [д/Н] ' >&2
  local ans; read -r ans
  case "$ans" in д|Д|y|Y|да|Да) ;; *) echo "Без ADB проверка невозможна. Другой путь: brew install android-platform-tools" >&2; exit 1;; esac
  mkdir -p "$HOME/pintel_adb"
  curl -fL --progress-bar -o "$HOME/pintel_adb/platform-tools.zip" \
       https://dl.google.com/android/repository/platform-tools-latest-darwin.zip || { echo "Не скачалось." >&2; exit 1; }
  (cd "$HOME/pintel_adb" && unzip -oq platform-tools.zip) || { echo "Не распаковалось." >&2; exit 1; }
  xattr -dr com.apple.quarantine "$HOME/pintel_adb/platform-tools" 2>/dev/null || true
  printf '%s' "$HOME/pintel_adb/platform-tools/adb"
}

ADB=$(find_adb)
[ -n "$ADB" ] || ADB=$(install_adb)
[ -x "$ADB" ] || { echo "ADB не найден: $ADB"; exit 1; }

: > "$REPORT"
say "Проверка Android по проводу — $STAMP"
say "ADB: $ADB ($("$ADB" version 2>/dev/null | head -1))"
line

"$ADB" start-server >/dev/null 2>&1

# --- ждём телефон ---------------------------------------------------------
say "Подключите телефон кабелем. На телефоне должна быть включена отладка по USB."
STATE=""
for i in $(seq 1 60); do
  LIST=$("$ADB" devices 2>/dev/null | sed -n '2,$p' | grep -v '^$' || true)
  if   printf '%s\n' "$LIST" | grep -q $'\tdevice$';       then STATE=device; break
  elif printf '%s\n' "$LIST" | grep -q $'\tunauthorized$'; then
       [ "$STATE" = unauthorized ] || echo "  Телефон виден, но не разрешил отладку: нажмите на телефоне «Разрешить»."
       STATE=unauthorized
  elif printf '%s\n' "$LIST" | grep -q 'no permissions';    then
       [ "$STATE" = noperm ] || echo "  Телефон виден, но компьютер к нему не пускают (режим USB?)."
       STATE=noperm
  elif printf '%s\n' "$LIST" | grep -q $'\toffline$';       then
       [ "$STATE" = offline ] || echo "  Телефон в состоянии offline: переподключите кабель."
       STATE=offline
  else
       [ "$STATE" = none ] || echo "  Телефон не виден: проверьте кабель, отладку по USB и Auto Blocker (Samsung)."
       STATE=none
  fi
  sleep 3
done
raw "adb devices -l:"; "$ADB" devices -l >> "$REPORT" 2>&1
if [ "$STATE" != device ]; then
  line; say "ИТОГ: отладка по USB НЕ заработала за 3 минуты (состояние: $STATE)."
  say "Если на телефоне Samsung включён Auto Blocker (Настройки → Безопасность и конфиденциальность → Auto Blocker),"
  say "выключите его, переподключите кабель и запустите проверку снова. Запишите, помогло ли."
  say "Отчёт: $REPORT"; exit 2
fi
say "Отладка по USB: работает, телефон разрешил компьютер."
line

sh_()   { "$ADB" shell "$@" 2>&1 | tr -d '\r'; }
prop()  { sh_ getprop "$1"; }

# --- паспорт телефона -----------------------------------------------------
MANUF=$(prop ro.product.manufacturer); MODEL=$(prop ro.product.model); NAME=$(prop ro.product.name)
REL=$(prop ro.build.version.release);  SDK=$(prop ro.build.version.sdk)
PATCH=$(prop ro.build.version.security_patch); ONEUI=$(prop ro.build.version.oneui)
BUILD=$(prop ro.build.display.id); FIRSTAPI=$(prop ro.product.first_api_level)
say "Телефон: $MANUF $MODEL ($NAME)"
say "Android: $REL (SDK $SDK), первая версия на заводе: SDK ${FIRSTAPI:-?}, патч безопасности: $PATCH"
ONEUI_H=""; [ -n "$ONEUI" ] && ONEUI_H=$(perl -e '$v=shift; $a=int($v/10000); $b=int($v/100)%100; $c=$v%100; print $c ? "$a.$b.$c" : "$a.$b"' "$ONEUI")
[ -n "$ONEUI_H" ] && say "One UI: $ONEUI_H"
say "Сборка: $BUILD"
if [ -n "$SDK" ] && [ "$SDK" -lt 29 ] 2>/dev/null; then
  say "ПРИНИМАЕМ: НЕТ — старее Android 10."
  ACCEPT=нет
else
  say "ПРИНИМАЕМ: да (Android 10 и новее)."; ACCEPT=да
fi
line

# --- серийник ---------------------------------------------------------------
USBSER=$("$ADB" get-serialno 2>/dev/null | tr -d '\r')
PROPSER=$(prop ro.serialno)
mask4() { perl -e '$s=shift; print length($s)>4 ? substr($s,0,4)."*"x(length($s)-4) : $s' "$1"; }
raw "серийник по USB: $USBSER"; raw "серийник ro.serialno: $PROPSER"
say "Серийник: $( [ -n "$PROPSER" ] && echo "прочитан ($(mask4 "$PROPSER"))" || echo "НЕ прочитан" ); по USB: $( [ -n "$USBSER" ] && mask4 "$USBSER" || echo нет )"
line

# --- IMEI -------------------------------------------------------------------
# Коды команд из IPhoneSubInfo.aidl (только чтение):
#   Android 11+ : 1 = getDeviceId(pkg), 4 = getDeviceIdForPhone(phoneId, pkg, feature)
#   Android 10  : 1 = getDeviceId(pkg), 3 = getDeviceIdForPhone(phoneId, pkg)
digits15() { perl -ne 'if (/\x27(.*)\x27/) { $s=$1; $s=~s/[.\s]//g; print $s }' | perl -ne 'while (/(\d{15})/g) { print "$1\n" }' | head -1; }
luhn_ok()  { perl -e '$s=shift; @d=reverse split //,$s; $t=0; for $i (0..$#d){ $n=$d[$i]; if($i%2){ $n*=2; $n-=9 if $n>9 } $t+=$n } exit($t%10?1:0)' "$1"; }
maskimei() { perl -e '$s=shift; print substr($s,0,8)."******".substr($s,-1)' "$1"; }

imei_try() {  # $1 — подпись, остальное — аргументы service call; результат — в IMEI_VAL
  local label=$1; shift
  IMEI_VAL=""
  local out; out=$(sh_ "service call iphonesubinfo $*")
  raw "service call iphonesubinfo $*"; raw "$out"
  local v; v=$(printf '%s\n' "$out" | digits15)
  if [ -n "$v" ]; then
    IMEI_VAL=$v
    if luhn_ok "$v"; then say "$label: прочитан, 15 цифр, контрольная цифра верна ($(maskimei "$v"))"
    else say "$label: 15 цифр есть, но контрольная цифра НЕ сходится ($(maskimei "$v")) — подозрительно"; fi
  else
    local why; why=$(printf '%s\n' "$out" | grep -o -E 'SecurityException[^)]*|Exception[^)]*|not found|Permission[^)]*|Result: Parcel\([^)]*' | head -1)
    say "$label: НЕ прочитан (${why:-пустой ответ})"
  fi
}
IMEI1=""; IMEI2=""; IMEI_VAL=""
if [ "$SDK" -ge 30 ] 2>/dev/null; then
  imei_try "IMEI (основная команда)" 1 s16 $PKG; IMEI1=$IMEI_VAL
  if [ -z "$IMEI1" ]; then imei_try "IMEI слот 1" 4 i32 0 s16 $PKG s16 '""'; IMEI1=$IMEI_VAL; fi
  imei_try "IMEI слот 2" 4 i32 1 s16 $PKG s16 '""'; IMEI2=$IMEI_VAL
elif [ "$SDK" -ge 29 ] 2>/dev/null; then
  imei_try "IMEI (основная команда)" 1 s16 $PKG; IMEI1=$IMEI_VAL
  if [ -z "$IMEI1" ]; then imei_try "IMEI слот 1" 3 i32 0 s16 $PKG; IMEI1=$IMEI_VAL; fi
  imei_try "IMEI слот 2" 3 i32 1 s16 $PKG; IMEI2=$IMEI_VAL
else
  say "IMEI: не читаем — телефон старее Android 10, не принимаем."
fi
[ -n "$IMEI1" ] && [ -n "$IMEI2" ] && [ "$IMEI1" = "$IMEI2" ] && say "IMEI слот 2 совпал со слотом 1 — у телефона одна SIM или второй слот отдаёт тот же номер."
raw "IMEI1=$IMEI1"; raw "IMEI2=$IMEI2"
say "Сверьте IMEI из файла отчёта с тем, что показывает телефон: Настройки → Сведения о телефоне."
line

# --- загрузчик, Knox, SIM, память -------------------------------------------
say "Knox warranty_bit (0 = не трогали): $(prop ro.boot.warranty_bit)"
say "Загрузчик заблокирован (flash.locked, 1 = да): $(prop ro.boot.flash.locked)"
say "Проверка загрузки (verifiedbootstate, green = норма): $(prop ro.boot.verifiedbootstate); vbmeta: $(prop ro.boot.vbmeta.device_state)"
say "SIM: $(prop gsm.sim.state) ; оператор: $(prop gsm.operator.alpha)"
say "Память /data: $(sh_ df -h /data | tail -1)"
line

# --- что может мешать проводу -----------------------------------------------
say "Настройки, которые могут мешать установке по проводу (для сведения):"
sh_ settings list global | grep -i -E 'blocker|verifier|adb_enabled|install_non_market|package_verifier' | sed 's/^/  global: /' | tee -a "$REPORT"
sh_ settings list secure | grep -i -E 'blocker|install' | sed 's/^/  secure: /' | tee -a "$REPORT"
say "Менеджер пакетов отвечает: $( sh_ pm path com.android.settings | grep -q package: && echo да || echo НЕТ )"
line

# --- режим trade-in (Android 16) --------------------------------------------
TIM=$(sh_ tradeinmode getstatus | head -5)
raw "tradeinmode getstatus:"; raw "$TIM"
if printf '%s\n' "$TIM" | grep -q -i -E 'not found|inaccessible|unknown command|No such'; then
  say "Режим trade-in: команды на этой прошивке НЕТ."
else
  say "Режим trade-in: команда ЕСТЬ (на телефоне в использовании полный ответ не ожидается). Ответ: $(printf '%s' "$TIM" | head -2 | tr '\n' ' ')"
fi
line

# --- итог -------------------------------------------------------------------
say "ИТОГ"
say "  телефон: $MANUF $MODEL, Android $REL${ONEUI_H:+, One UI $ONEUI_H}; принимаем: $ACCEPT"
say "  отладка по USB: работает"
say "  IMEI 1: $( [ -n "$IMEI1" ] && echo "прочитан ($(maskimei "$IMEI1"))" || echo "НЕ прочитан" )"
say "  IMEI 2: $( [ -n "$IMEI2" ] && echo "прочитан ($(maskimei "$IMEI2"))" || echo "нет / не прочитан" )"
say "  серийник: $( [ -n "$PROPSER" ] && echo прочитан || echo "НЕ прочитан" )"
say "  Knox: warranty_bit=$(prop ro.boot.warranty_bit), загрузчик locked=$(prop ro.boot.flash.locked)"
say ""
say "Полный отчёт (с полным IMEI — не пересылайте его в чаты): $REPORT"
say "Запишите отдельно: был ли включён Auto Blocker, пришлось ли его выключать, и сколько минут заняло включение отладки."
