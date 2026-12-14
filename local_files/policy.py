from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from shared.result import Err

HOME_PRIVATE_DIRS = frozenset({"library"})
PRIVATE_DIRS = frozenset(
    {
        ".ssh",
        ".gnupg",
        ".aws",
        ".azure",
        ".gcloud",
        ".kube",
        ".docker",
        ".git",
        ".lark-cli",
        ".password-store",
        ".claude",
        ".codex",
        ".terraform",
        ".direnv",
        "keystore",
    }
)
SECRET_NAME_PATTERNS = (
    ".env",
    ".env.*",
    ".envrc",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.ppk",
    "*.jks",
    "*.keystore",
    "*.kdbx",
    "*.ovpn",
    "*.tfvars",
    "*.tfstate",
    "*.tfstate.*",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".pgpass",
    ".my.cnf",
    ".vault-token",
    ".authinfo*",
    ".git-credentials",
    "*_history",
    "*.history",
    "credentials*",
    "secrets.*",
    "*service-account*.json",
    "wallet.dat",
)


OWN_DATA_TOOLS = (
    "这是 larkBot 自己的数据：任务配置用 list_jobs，"
    "运行输出和诊断用 get_job_runs，脚本用 get_script"
)


def name_key(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


@dataclass(frozen=True)
class LocalAccess:
    home: Path
    roots: tuple[Path, ...]
    private_paths: tuple[Path, ...]

    def refusal(self, resolved: Path) -> Err | None:
        inside = _is_under(resolved, self.home) and any(
            _is_under(resolved, root) for root in self.roots
        )
        if not inside:
            return Err("local.outside_roots", f"{resolved} 不在允许读取的目录里")
        if any(_is_under(resolved, private) for private in self.private_paths):
            return Err("local.denied", f"{resolved} 可能有密钥或登录凭据，不能读；{OWN_DATA_TOOLS}")
        if self._is_private(resolved):
            return Err("local.denied", f"{resolved} 可能有密钥或登录凭据，不能读")
        return None

    def hides(self, resolved: Path) -> bool:
        return self.refusal(resolved) is not None

    def _is_private(self, resolved: Path) -> bool:
        if any(_is_under(resolved, private) for private in self.private_paths):
            return True
        names = _keys(resolved)[len(_keys(self.home)) :]
        if names and (names[0].startswith(".") or names[0] in HOME_PRIVATE_DIRS):
            return True
        return any(
            name in PRIVATE_DIRS
            or any(fnmatchcase(name, pattern) for pattern in SECRET_NAME_PATTERNS)
            for name in names
        )


def _keys(path: Path) -> tuple[str, ...]:
    return tuple(name_key(part) for part in path.parts)


def _is_under(path: Path, base: Path) -> bool:
    base_keys = _keys(base)
    return _keys(path)[: len(base_keys)] == base_keys
