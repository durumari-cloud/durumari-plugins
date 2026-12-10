# GitHub

## Issue and register

- GitHub CLI login token: `durumari-mcp secret put GITHUB_TOKEN --from-cmd -- gh auth token`
  (only after the user agrees; it stores the CLI's current token).
- Fine-grained personal access tokens are created in the GitHub web page. The person
  copies it; then pipe the clipboard into `secret put --stdin` with the expiry GitHub
  showed, or use the 비밀값 view:

  ```sh
  pbpaste | durumari-mcp secret put RELEASES_REPO_TOKEN --stdin --kind token \
    --expires-on 2027-12-05 \
    --issuance-url https://github.com/settings/personal-access-tokens \
    --rotation-url https://github.com/settings/personal-access-tokens
  ```
- Ask the user which repositories and permissions the token needs; prefer the narrowest.

## Deploy to Actions secrets

`gh secret set` reads the value from stdin when no `--body` is given:

```sh
durumari-mcp secret run --env VALUE=DEPLOY_KEY -- \
  sh -c 'printf %s "$VALUE" | gh secret set DEPLOY_KEY --repo owner/repo'
```

Add `--env <environment>` to `gh secret set` for environment secrets, or `--org` for
organization secrets. Never use `--body`.

## Rotate or revoke

Replacing a value in Durumari is approved on the secure screen: pipe the new token into
`secret put NAME --stdin --replace` with the token options and its new expiry. Revoke the
old token on GitHub separately; Durumari revocation does not recall a value already
delivered.
