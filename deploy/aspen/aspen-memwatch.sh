#!/bin/sh
# Posts to ntfy when aspen's macOS memory pressure or swap use crosses an alert line, and again when it clears.
# Runs every 60 s from LaunchAgent com.bcraig.aspen-memwatch; state in ~/.local/state/aspen-memwatch. ntfy access token: NTFY_ACCESS_TOKEN in env or ~/.config/pimlo/secrets.env (mode 600).
# Owner rule 10: aspen serves LLMs only; this small housekeeping job is the allowed exception.

SWAP_ALERT_MB=${SWAP_ALERT_MB:-8192}
SWAP_CLEAR_MB=${SWAP_CLEAR_MB:-6144}
state_dir=${MEMWATCH_STATE:-$HOME/.local/state/aspen-memwatch}
url=${MEMWATCH_NTFY:-https://ntfy.sh/your-topic}
token=${NTFY_ACCESS_TOKEN:-}
secrets_file=${MEMWATCH_SECRETS:-$HOME/.config/pimlo/secrets.env}
if [ -z "$token" ] && [ -f "$secrets_file" ]; then
  token=$(sed -n 's/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}NTFY_ACCESS_TOKEN=//p' "$secrets_file" | head -n 1 | tr -d '\r' | sed 's/[[:space:]]*$//')
  case $token in
    \"*\") token=${token#\"}; token=${token%\"} ;;
    \'*\') token=${token#\'}; token=${token%\'} ;;
  esac
fi

if [ -n "${MEMWATCH_PRESSURE:-}" ]; then
  level=$MEMWATCH_PRESSURE
else
  level=$(sysctl -n kern.memorystatus_vm_pressure_level)
fi
case $level in ''|*[!0-9]*) echo "$(date '+%F %T') aspen-memwatch: unexpected level value '$level'" >&2; exit 1 ;; esac
if [ -n "${MEMWATCH_SWAP_MB:-}" ]; then
  swap_mb=$MEMWATCH_SWAP_MB
else
  swap_mb=$(sysctl -n vm.swapusage | sed -n 's/.*used = \([0-9]*\)[.0-9]*M.*/\1/p')
fi
case $swap_mb in ''|*[!0-9]*) echo "$(date '+%F %T') aspen-memwatch: unexpected swap value '$swap_mb'" >&2; exit 1 ;; esac
case $level in
  2) name=warn ;;
  4) name=critical ;;
  *) name=$level ;;
esac

post() {
  # $1 title, $2 priority, $3 tags, $4 message; prints a POST line in dry-run mode
  if [ "${MEMWATCH_DRY:-0}" = 1 ]; then
    auth=noauth
    [ -n "$token" ] && auth=auth
    echo "POST|$1|$2|$4|$auth"
    rc=0
  elif [ -n "$token" ]; then
    # Token goes on stdin (-H @-) so it never appears in argv / ps.
    printf 'Authorization: Bearer %s\n' "$token" | /usr/bin/curl -fsS -m 10 -H @- -H "Title: $1" -H "Priority: $2" -H "Tags: $3" -d "$4" "$url" >/dev/null
    rc=$?
  else
    /usr/bin/curl -fsS -m 10 -H "Title: $1" -H "Priority: $2" -H "Tags: $3" -d "$4" "$url" >/dev/null
    rc=$?
  fi
  if [ $rc -eq 0 ]; then res=ok; else res=failed; fi
  echo "$(date '+%F %T') $1: $4 ($res)"
  return $rc
}

if [ "${1:-}" = --test ]; then
  post "aspen-memwatch: test" low test_tube "installed; pressure level $level, swap $swap_mb MB"
  exit $?
fi

mkdir -p "$state_dir"
state_file=$state_dir/state
P=0
S=0
if [ -f "$state_file" ]; then
  read -r P S < "$state_file"
fi
P=${P:-0}
S=${S:-0}

if [ "$level" -ge 2 ] && [ "$P" = 0 ]; then
  if post "aspen memory pressure: $name" high warning "macOS memory pressure is $name; swap $swap_mb MB used"; then
    P=1
  fi
fi
if [ "$level" -eq 1 ] && [ "$P" = 1 ]; then
  if post "aspen memory pressure: normal" default white_check_mark "back to normal; swap $swap_mb MB used"; then
    P=0
  fi
fi

if [ "$swap_mb" -ge "$SWAP_ALERT_MB" ] && [ "$S" = 0 ]; then
  if post "aspen swap: $swap_mb MB" high warning "swap use reached $swap_mb MB (alert at $SWAP_ALERT_MB MB)"; then
    S=1
  fi
fi
if [ "$swap_mb" -lt "$SWAP_CLEAR_MB" ] && [ "$S" = 1 ]; then
  if post "aspen swap: $swap_mb MB" default white_check_mark "swap use back under $SWAP_CLEAR_MB MB"; then
    S=0
  fi
fi

printf '%s %s\n' "$P" "$S" > "$state_file.tmp" && mv "$state_file.tmp" "$state_file"
exit 0
