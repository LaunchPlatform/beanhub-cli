# BeanHub Logout

`bh logout` revokes the access token [`bh login`](./login.md) saved for this computer, then removes the saved credential from this computer.

```bash
bh logout
```

Logout deletes the OS keychain entry and its reference in `~/.beanhub/config.toml`.
For plaintext logins, logout removes the token directly from the file without migrating it.
If you set `BEANHUB_ACCESS_TOKEN`, unset it first. Logout never revokes a token supplied through the environment.
If the file only held the token, logout deletes the file.
Other settings in the file, such as a default repository, stay in place.

Running logout when you are not logged in prints `Not logged in` and leaves the config file alone.

Logout calls BeanHub and deletes only this token. Other access tokens on the account stay.
If the token is already invalid, logout still removes it from this computer.
If BeanHub cannot be reached, or the revoke call fails, logout leaves you logged in so you can try again.

## Recover a lost keychain entry

If you restored a config without its keychain entry, first check that the original keychain is unlocked and `BEANHUB_API_URL` has the same value you used at login.
If the credential is permanently lost, revoke it on the [access tokens page](https://app.beanhub.io/access-tokens/), then run:

```bash
bh logout --forget-keyring-reference
```

This removes only the stale reference from the config. It cannot revoke a token or delete a remaining keychain entry.
Remove any leftover BeanHub CLI entry from the OS keychain and run `bh login` again.
