#!/bin/sh
# Author and committer addresses of a public repository.
#
# A public repository publishes every commit address. Only GitHub noreply addresses,
# GitHub itself (web merge commits) and opensource@durumari.cloud are accepted. Output
# names offending commits by hash, never by address.
#
#   sh .github/scripts/commit-emails.sh all              # whole history (CI: main, schedule)
#   sh .github/scripts/commit-emails.sh range A..B       # a range (CI: pull requests)
#   sh .github/scripts/commit-emails.sh install-hook     # once per clone: check before push
#   sh .github/scripts/commit-emails.sh pre-push         # what the installed hook runs
#
# KNOWN: commits already on main before this check covered whole history. They are
# accepted by hash so the whole-history check can pass; rewriting them is a separate
# decision.
set -eu

KNOWN="cba2c71ab663d5386c1bab799be912cbbc8ac7e4 63fffcc64723d0cca04c9015595b5690da5852de"

check() {
	bad=$(git log --format='%H %ae %ce' "$@" | awk -v known="$KNOWN" '
		BEGIN { n = split(known, k, " "); for (i = 1; i <= n; i++) skip[k[i]] = 1 }
		skip[$1] { next }
		{
			if (NF < 3) { print substr($1, 1, 12); next }
			for (i = 2; i <= 3; i++)
				if ($i !~ /@users\.noreply\.github\.com$/ && $i != "noreply@github.com" && $i != "opensource@durumari.cloud") {
					print substr($1, 1, 12); break
				}
		}' | tr '\n' ' ')
	if [ -n "$bad" ]; then
		echo "::error::Commit as opensource@durumari.cloud or a GitHub noreply address (git config user.email). Commits: ${bad% }" >&2
		return 1
	fi
}

case "${1:-}" in
all)
	check HEAD
	;;
range)
	shift
	check "$@"
	;;
pre-push)
	# stdin: <local ref> <local sha> <remote ref> <remote sha> per pushed ref.
	status=0
	while read -r _local_ref local_sha _remote_ref _remote_sha; do
		case "$local_sha" in *[!0]*) ;; *) continue ;; esac # a deletion pushes no commit
		check "$local_sha" --not --remotes || status=1
	done
	exit "$status"
	;;
install-hook)
	hooks=$(git rev-parse --git-path hooks)
	mkdir -p "$hooks"
	if [ -e "$hooks/pre-push" ] && ! grep -q 'commit-emails.sh pre-push' "$hooks/pre-push"; then
		echo "$hooks/pre-push exists and is not this check; add this line to it:" >&2
		# shellcheck disable=SC2016 # printed for the person, expanded when the hook runs
		echo '  sh "$(git rev-parse --show-toplevel)/.github/scripts/commit-emails.sh" pre-push' >&2
		exit 1
	fi
	# shellcheck disable=SC2016 # expanded when the hook runs
	printf '%s\n' '#!/bin/sh' 'exec sh "$(git rev-parse --show-toplevel)/.github/scripts/commit-emails.sh" pre-push' > "$hooks/pre-push"
	chmod +x "$hooks/pre-push"
	email=$(git config user.email || true)
	domain=${email##*@}
	case "$email" in
	*@users.noreply.github.com | opensource@durumari.cloud) echo "pre-push check installed; user.email domain: $domain" ;;
	*) echo "pre-push check installed. user.email here is not a noreply address (domain: ${domain:-none}): run git config user.email <id>+<login>@users.noreply.github.com" >&2 ;;
	esac
	;;
*)
	echo "usage: commit-emails.sh all | range <rev-range> | pre-push | install-hook" >&2
	exit 2
	;;
esac
