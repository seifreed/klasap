<p align="center">
  <img src="https://img.shields.io/badge/KL--ASAP-Kaspersky%20ASAP%20API%20Client-blue?style=for-the-badge" alt="KL-ASAP">
</p>

<h1 align="center">kl-asap</h1>

<p align="center">
  <strong>Python client and command-line interface for the Kaspersky ASAP Open API</strong>
</p>

<p align="center">
  <a href="https://github.com/seifreed/klasap/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/seifreed/klasap/ci.yml?branch=main&style=flat-square&logo=github&label=CI" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.15%2B-blue?style=flat-square&logo=python&logoColor=white" alt="Python 3.15+">
  <a href="https://support.kaspersky.com/kasap/1.0/242743"><img src="https://img.shields.io/badge/API-Kaspersky%20ASAP-blue?style=flat-square" alt="Kaspersky ASAP API"></a>
</p>

<p align="center">
  <a href="https://github.com/seifreed/klasap"><img src="https://img.shields.io/badge/source-GitHub-181717?style=flat-square&logo=github" alt="GitHub repository"></a>
  <a href="https://support.kaspersky.com/kasap/1.0/242743"><img src="https://img.shields.io/badge/API%20reference-Kaspersky-blue?style=flat-square&logo=readthedocs&logoColor=white" alt="API reference"></a>
</p>

---

## Overview

**kl-asap** is a synchronous Python library and CLI for calling the Kaspersky ASAP API. It uses Bearer-token authentication and the `/openapi/v1` endpoints in the [official API reference](https://support.kaspersky.com/kasap/1.0/242743).

### Key Features

| Feature | Description |
|---------|-------------|
| **Python client** | Context-managed HTTP client with methods for supported ASAP operations |
| **Command-line interface** | Invoke supported operations or send a request to another relative API path |
| **Credential handling** | Environment variables or a private JSON config file, with HTTPS and file-permission validation |
| **Cross-platform checks** | GitHub Actions workflow for Ubuntu, Windows, and macOS |

### Supported API Operations

```text
GET     /openapi/v1/groups
POST    /openapi/v1/users/info
POST    /openapi/v1/users
POST    /openapi/v1/report
PATCH   /openapi/v1/user/{user_id}
DELETE  /openapi/v1/user/{user_id}
POST    /openapi/v1/groups/{group_id}/pass-education
```

The generic `request` operation also accepts other documented or tenant-specific relative API paths.

---

## Installation

### From Source

```bash
git clone https://github.com/seifreed/klasap.git
cd klasap
python -m pip install .
```

After the first release is published, install it from PyPI with:

```bash
python -m pip install kl-asap
```

---

## Quick Start

Set `KL_ASAP_URL` to your ASAP API base URL and `KL_ASAP` to your API key, then run:

```bash
kl-asap groups
```

Send a JSON body to an API path with:

```bash
kl-asap request POST openapi/v1/report --body '{"lng":"en"}'
```

---

## CLI Usage

```bash
# List training groups
kl-asap groups

# Generate a user training report
kl-asap report --language en --email user@example.com --page 1

# Get a user's portal link
kl-asap user-info user@example.com

# Create a user and assign a training group
kl-asap create-user --full-name 'Ada Lovelace' --short-name Ada --email ada@example.com --group-id 0123456789abcdef01234567

# Update or delete a user
kl-asap update-user 0123456789abcdef01234567 --body '{"groupId":"abcdef0123456789abcdef01"}'
kl-asap delete-user 0123456789abcdef01234567

# Complete courses and issue certificates for a group
kl-asap pass-education 0123456789abcdef01234567
```

`pass-education` completes assigned courses and issues certificates for the group without sending notifications. Use state-changing commands deliberately. The API limits each method to 10 requests per second.

For a custom API operation, pass a relative path and optional JSON parameters or body:

```bash
kl-asap request GET openapi/v1/groups --params '{"page":1}'
kl-asap request POST openapi/v1/report --body '{"lng":"en"}'
```

Commands print the response body and exit unsuccessfully for HTTP or connection errors. When stdout is an interactive terminal, control characters in responses are escaped; redirected output preserves the response text for scripts.

---

## Python Library

```python
from kl_asap import AsapClient, load_config

with AsapClient(load_config()) as client:
    response = client.groups()
    print(response.json())
```

`Config` validates API URLs whether created directly or loaded from a file/environment. `AsapClient` is synchronous and closes its HTTP connection pool when the context exits.

---

## Configuration

Environment variables override the optional `~/.kl-asap.json` file:

```json
{
  "url": "https://asap-api.k-asap.eu",
  "api_key": "your-api-key"
}
```

Set the environment variables with:

```bash
export KL_ASAP_URL="https://asap-api.k-asap.eu"
export KL_ASAP="your-api-key"
```

On POSIX systems, keep the config file private (`chmod 600 ~/.kl-asap.json`). The client rejects symlinks, non-regular or group/world-readable config files, and files larger than 64 KiB. It requires HTTPS except for the exact loopback hosts `localhost` and `127.0.0.1` during local development.

---

## Requirements

- Python 3.15 or newer
- HTTPX and Typer (installed automatically as runtime dependencies)
- See [pyproject.toml](pyproject.toml) for project metadata and dependency declarations

---

<p align="center">
  <sub>Built for automating Kaspersky ASAP training workflows</sub>
</p>
