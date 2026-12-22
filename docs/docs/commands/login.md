# BeanHub Login

We provide BeanHub-CLI as a standalone tool to work without a [BeanHub](https://beanhub.io) account in most cases.
However, some features are for paid BeanHub members only and require access to your BeanHub account, such as [BeanHub Connect](https://beanhub.io/blog/2024/06/24/introduction-of-beanhub-connect/)'s sync and dump.
For those operations, you need to run the login command first.

It's very easy to log in to your BeanHub account with BeanHub-CLI. Simply run:

```bash
bh login
```

It will open up an Access Token creation page on BeanHub website in your browser like this:

![BeanHub Access Token permission grant Screenshot](/img/auth-session-screenshot.png){: .center }

It may ask you to log into your BeanHub account on the browser first if you haven't logged in yet.
If your local environment doesn't allow BeanHub-CLI to open the page in the browser automatically, you can copy the shown URL and open the page manually.
Once the page is present, please compare the authentication code shown by the command line tool and the one shown on the website to ensure they are identical before granting access.
You can change the scope of access grant for your login session when creating it or change it later on the [BeanHub Access Token management page](https://app.beanhub.io/access-tokens/).

## Where credentials are stored

By default, `bh login` saves the access token in macOS Keychain, Windows Credential Manager, or a supported Linux Secret Service or KWallet backend.
On Linux, start an unlocked desktop keyring in your session. KWallet also needs Python D-Bus bindings.
The CLI stores a keychain reference and settings such as your default repository in `~/.beanhub/config.toml`.
Keep this file. The reference is tied to the API URL used during login.

On the first authenticated command after upgrading, the CLI moves an existing plaintext token into the keychain.
It checks that the saved token can be read back before replacing the config file.
If the keychain is unavailable or verification fails, the command stops and the original file stays in place.
Old backups may still contain the token. To rotate it, run [`bh logout`](./logout.md) and log in again.

## CI and headless systems

For CI, set `BEANHUB_ACCESS_TOKEN` through the CI system's secret manager.
It takes precedence over saved credentials. The CLI does not save that value or migrate credentials while it is set.
Unset it before running `bh login` or `bh logout`.

If you need persistent credentials without a keychain, you can opt in to plaintext storage.

```bash
bh login --token-storage file
```

This choice persists for that login. Anyone who can read the file can use the token.
To keep using a legacy plaintext token without migrating it, set `BEANHUB_TOKEN_STORAGE=file` for each command.
This environment variable also sets the default for new logins. The CLI never copies a keychain token back into the file.

If you are already logged in, run [`bh logout`](./logout.md) before changing storage or logging in again.

Use a regular config file for credential changes. The CLI refuses to replace a symlink or a file with multiple hard links because doing so could leave a plaintext copy behind.
