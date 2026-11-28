# Sourced by the infra scripts: loads <repo>/.env without overriding variables
# that are already set in the shell.
_ENV_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.env"
if [ -f "$_ENV_FILE" ]; then
  while IFS='=' read -r _key _value || [ -n "$_key" ]; do
    _key="${_key//[[:space:]]/}"
    case "$_key" in ''|\#*) continue ;; esac
    _value="${_value%%#*}"                               # strip trailing comment
    _value="${_value#"${_value%%[![:space:]]*}"}"        # trim leading space
    _value="${_value%"${_value##*[![:space:]]}"}"        # trim trailing space
    _value="${_value%\"}"; _value="${_value#\"}"         # strip optional quotes
    if [ -z "${!_key+x}" ] && [ -n "$_value" ]; then
      export "$_key=$_value"
    fi
  done < "$_ENV_FILE"
fi
unset _ENV_FILE _key _value
