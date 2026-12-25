#!/usr/bin/env python3
"""Asistente para migrar tus repos de GitHub a Codeberg.

Uso:  ./github2codeberg.py            asistente completo
      ./github2codeberg.py --dry-run  solo muestra el plan, no cambia nada

Tokens: se toman de GITHUB_TOKEN / CODEBERG_TOKEN, de `gh`, o se piden.
Nunca se guardan en disco. Se puede repetir sin riesgo: los repos que ya
existen en Codeberg no se sobrescriben.
"""
import argparse
import base64
import getpass
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GH_API = "https://api.github.com"
CB = "https://codeberg.org"
CB_API = CB + "/api/v1"
MIB = 1024  # GitHub da los tamaños en KiB
MIGRATE_TIMEOUT = 900  # segundos

COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def paint(code, text):
    return f"\033[{code}m{text}\033[0m" if COLOR else str(text)


def title(text):
    print("\n" + paint("1;36", f"== {text} =="))


def ok(text):
    print(paint("32", "✓ ") + text)


def warn(text):
    print(paint("33", "! ") + text)


def err(text):
    print(paint("31", "✗ ") + text)


def ask(question, default=True):
    hint = "S/n" if default else "s/N"
    while True:
        answer = input(f"{question} [{hint}] ").strip().lower()
        if not answer:
            return default
        if answer in ("s", "si", "sí", "y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


# ---------------------------------------------------------------- HTTP

class ApiError(Exception):
    """status 0 = sin respuesta (red caída o timeout)."""

    def __init__(self, status, message):
        super().__init__(f"HTTP {status}: {message}" if status else message)
        self.status = status


def api(method, url, token, scheme, body=None, timeout=60):
    headers = {
        "Accept": "application/json",
        "User-Agent": "github2codeberg",
        "Authorization": f"{scheme} {token}",
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(4):
        req = urllib.request.Request(url, data, headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                raw = res.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            if e.code == 429 and attempt < 3:
                retry = e.headers.get("Retry-After", "")
                wait = min(int(retry), 600) if retry.isdigit() else 60
                warn(f"Límite de peticiones; espero {wait} s...")
                time.sleep(wait)
                continue
            try:
                message = json.loads(raw).get("message") or raw
            except (ValueError, AttributeError):
                message = raw
            raise ApiError(e.code, message[:300]) from None
        except (OSError, ValueError) as e:
            raise ApiError(0, f"sin respuesta válida ({e})") from None


def github(method, path, token, body=None):
    return api(method, GH_API + path, token, "Bearer", body)


def codeberg(method, path, token, body=None, timeout=60):
    return api(method, CB_API + path, token, "token", body, timeout)


def quote(text):
    return urllib.parse.quote(text, safe="")


# ---------------------------------------------------------------- git

def git_refs(url, user, token):
    """Ramas y tags remotos {ref: sha}. None si no se pudo leer."""
    basic = base64.b64encode(f"{user}:{token}".encode()).decode()
    # La credencial va por entorno para que no aparezca en `ps`.
    env = dict(
        os.environ,
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_COUNT="2",
        GIT_CONFIG_KEY_0="http.extraHeader",
        GIT_CONFIG_VALUE_0=f"Authorization: Basic {basic}",
        GIT_CONFIG_KEY_1="credential.helper",
        GIT_CONFIG_VALUE_1="",
    )
    try:
        out = subprocess.run(
            ["git", "ls-remote", "--heads", "--tags", url],
            env=env, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None
    if out.returncode:
        return None
    return {ref: sha for sha, ref in
            (line.split("\t", 1) for line in out.stdout.splitlines())}


# ---------------------------------------------------------------- pasos

def github_login():
    title("1. GitHub")
    token = os.environ.get("GITHUB_TOKEN")
    if not token and shutil.which("gh"):
        out = subprocess.run(["gh", "auth", "token"],
                             capture_output=True, text=True)
        token = out.stdout.strip()
    if not token:
        print("Crea un token en https://github.com/settings/tokens (permiso «repo»)")
        token = getpass.getpass("Token de GitHub (no se verá): ").strip()
    login = github("GET", "/user", token)["login"]
    ok(f"Conectado como {login}")
    return token, login


def list_repos(token):
    repos, page = [], 1
    while True:
        batch = github(
            "GET", f"/user/repos?affiliation=owner&per_page=100&page={page}", token)
        repos += batch
        if len(batch) < 100:
            return sorted(repos, key=lambda r: r["name"].lower())
        page += 1


def describe(r):
    tags = ["privado" if r["private"] else "público"]
    if r["fork"]:
        tags.append("fork")
    if r["archived"]:
        tags.append("archivado")
    if not r["private"] and not r["license"]:
        tags.append("sin licencia")
    return f"{r['name']:<40} {r['size'] / MIB:>8.1f} MiB  {', '.join(tags)}"


def choose(repos):
    title("2. Elegir repos")
    print(f"Tienes {len(repos)} repos: "
          f"{sum(r['private'] for r in repos)} privados, "
          f"{sum(r['fork'] for r in repos)} forks, "
          f"{sum(r['archived'] for r in repos)} archivados.")
    if any(r["fork"] for r in repos) and not ask("¿Incluir forks?", False):
        repos = [r for r in repos if not r["fork"]]
    if any(r["private"] for r in repos) and not ask("¿Incluir privados?", False):
        repos = [r for r in repos if not r["private"]]
    if any(r["archived"] for r in repos) and not ask("¿Incluir archivados?"):
        repos = [r for r in repos if not r["archived"]]
    if not repos or ask(f"¿Migrar los {len(repos)} que quedan? (n = elegir a mano)"):
        return repos

    lines = [f"{i:>3}  {describe(r)}" for i, r in enumerate(repos, 1)]
    if shutil.which("fzf"):
        out = subprocess.run(
            ["fzf", "--multi", "--reverse",
             "--header", "TAB marca, ENTER confirma, ESC cancela"],
            input="\n".join(lines), stdout=subprocess.PIPE, text=True)
        picked = {int(line.split()[0]) for line in out.stdout.splitlines()}
    else:
        print("\n".join(lines))
        while True:
            answer = input("Números separados por espacios: ").split()
            if all(n.isdigit() and 1 <= int(n) <= len(repos) for n in answer):
                picked = {int(n) for n in answer}
                break
            err("Hay algún número no válido.")
    return [r for i, r in enumerate(repos, 1) if i in picked]


def show_plan(repos):
    title("3. Plan")
    for r in repos:
        print("  " + describe(r))
    total = sum(r["size"] for r in repos) / MIB
    private = sum(r["size"] for r in repos if r["private"]) / MIB
    print(f"\nTotal: {len(repos)} repos, {total:.1f} MiB (aprox.)")

    unlicensed = [r for r in repos if not r["private"] and not r["license"]]
    if unlicensed:
        warn(f"{len(unlicensed)} repos públicos sin licencia detectada. "
             "Codeberg exige una licencia libre.")
    if any(r["private"] for r in repos):
        warn("Codeberg solo admite privados ligados a software libre o cosas "
             "personales pequeñas.")
    if private > 100:
        warn(f"Los privados suman {private:.0f} MiB; el límite es 100 MB.")
    if total > 750:
        warn("Superas 750 MiB de Git: Codeberg pide solicitar espacio antes.")
    if len(repos) > 100:
        warn("El límite por cuenta es de 100 repos.")
    print("Codeberg tampoco admite proyectos hechos mayormente con IA generativa "
          "ni de criptomonedas.\n"
          f"Reglas: {CB}/Codeberg/org/src/branch/main/TermsOfUse.md")


def codeberg_login():
    title("4. Codeberg")
    token = os.environ.get("CODEBERG_TOKEN")
    if not token:
        print(f"Crea un token en {CB}/user/settings/applications con permisos:\n"
              "  repository: lectura y escritura\n  user: lectura")
        token = getpass.getpass("Token de Codeberg (no se verá): ").strip()
    login = codeberg("GET", "/user", token)["login"]
    ok(f"Conectado como {login}")
    return token, login


def choose_source_token(repos, metadata, gh_token):
    """Token que Codeberg usará para leer de GitHub, o None si no hace falta."""
    if not metadata and not any(r["private"] for r in repos):
        return None
    print("\nCodeberg necesita un token para leer de GitHub, así que se le enviará.\n"
          "Lo más seguro es uno temporal de solo lectura (Contents, Issues,\n"
          "Pull requests y Metadata), que borras al terminar:\n"
          "  https://github.com/settings/personal-access-tokens/new")
    token = getpass.getpass("Pega ese token (ENTER = usar tu token actual): ").strip()
    if token:
        github("GET", "/user", token)  # falla pronto si no vale
        return token
    if ask("¿Seguro que quieres enviar a Codeberg tu token actual de GitHub?", False):
        return gh_token
    sys.exit("Cancelado. No se ha migrado nada.")


def migrate_body(repo, owner, metadata, token):
    body = {
        "clone_addr": repo["clone_url"],
        "repo_owner": owner,
        "repo_name": repo["name"],
        "description": repo["description"] or "",
        "private": repo["private"],
        "wiki": bool(repo["has_wiki"]),
        "lfs": True,
        "mirror": False,
        "service": "github" if metadata else "git",
    }
    if metadata:
        for item in ("issues", "labels", "milestones", "pull_requests", "releases"):
            body[item] = True
        body["auth_token"] = token
    elif repo["private"]:
        body["auth_username"] = "x-access-token"
        body["auth_password"] = token
    return body


class Migrator:
    def __init__(self, gh_token, gh_user, cb_token, cb_user, metadata, src_token):
        self.gh_token, self.gh_user = gh_token, gh_user
        self.cb_token, self.cb_user = cb_token, cb_user
        self.metadata, self.src_token = metadata, src_token

    def path(self, repo):
        return f"/repos/{quote(self.cb_user)}/{quote(repo['name'])}"

    def exists(self, repo):
        try:
            codeberg("GET", self.path(repo), self.cb_token)
            return True
        except ApiError as e:
            if e.status == 404:
                return False
            raise

    def compare(self, repo):
        """(¿coincide?, detalle). Codeberg puede tener refs de más, no de menos."""
        src = git_refs(repo["clone_url"], self.gh_user, self.gh_token)
        dst = git_refs(f"{CB}/{quote(self.cb_user)}/{quote(repo['name'])}.git",
                       self.cb_user, self.cb_token)
        if src is None or dst is None:
            return False, "no pude leer las ramas para comparar"
        missing = [ref for ref, sha in src.items() if dst.get(ref) != sha]
        if missing:
            return False, f"{len(missing)} ramas/tags faltan o difieren"
        if dst and not src:
            return False, "vacío en GitHub pero no en Codeberg"
        return True, f"{len(src)} ramas/tags verificados"

    def wait_after_timeout(self, repo):
        """El servidor puede seguir migrando aunque se corte la conexión."""
        warn("  Se cortó la espera; compruebo si Codeberg sigue trabajando...")
        for _ in range(20):
            time.sleep(30)
            try:
                if not self.exists(repo):
                    return "falló", "Codeberg descartó la migración"
            except ApiError:
                continue
            if self.compare(repo)[0]:
                return "revisar", ("el código está completo, pero no pude confirmar "
                                   "issues/releases/wiki")
        return "revisar", "sin confirmar; vuelve a ejecutar el script más tarde"

    def copy_settings(self, repo):
        """Detalles que la migración no copia. Devuelve los que fallaron."""
        failed = []
        if repo.get("topics"):
            try:
                codeberg("PUT", self.path(repo) + "/topics", self.cb_token,
                         {"topics": repo["topics"][:25]})
            except ApiError:
                failed.append("topics")
        settings = {}
        if repo.get("homepage"):
            settings["website"] = repo["homepage"]
        if repo["archived"]:
            settings["archived"] = True
        if settings:
            try:
                codeberg("PATCH", self.path(repo), self.cb_token, settings)
            except ApiError:
                failed.append("web/archivado")
        return failed

    def run(self, repo):
        """Devuelve (estado, detalle); estado: migrado, ya estaba, revisar, falló."""
        try:
            if self.exists(repo):
                same, detail = self.compare(repo)
                if same:
                    return "ya estaba", detail
                return "revisar", f"ya existe en Codeberg y no lo toco: {detail}"
            codeberg("POST", "/repos/migrate", self.cb_token,
                     migrate_body(repo, self.cb_user, self.metadata, self.src_token),
                     timeout=MIGRATE_TIMEOUT)
        except ApiError as e:
            if e.status in (0, 502, 504):
                return self.wait_after_timeout(repo)
            return "falló", str(e)
        same, detail = self.compare(repo)
        if not same:
            return "revisar", detail
        failed = self.copy_settings(repo)
        if failed:
            detail += f" (no se copió: {', '.join(failed)})"
        return "migrado", detail


def migrate_all(migrator, repos):
    title("5. Migración")
    results = []
    try:
        for i, repo in enumerate(repos, 1):
            print(f"[{i}/{len(repos)}] {repo['name']}...", flush=True)
            state, detail = migrator.run(repo)
            show = {"falló": err, "revisar": warn}.get(state, ok)
            show(f"{state}: {detail}")
            results.append((repo, state, detail))
            if i < len(repos):
                time.sleep(2)  # sin prisas con un servicio comunitario
    except KeyboardInterrupt:
        warn("Interrumpido. El repo en curso puede seguir migrando en Codeberg.")
    return results


def summary(results, total):
    title("Resumen")
    for state in ("migrado", "ya estaba", "revisar", "falló"):
        group = [(r, d) for r, s, d in results if s == state]
        if group:
            print(f"{state}: {len(group)}")
        if state in ("revisar", "falló"):
            for repo, detail in group:
                print(f"  - {repo['name']}: {detail}")
    if len(results) < total:
        print(f"sin procesar: {total - len(results)}")


def archive_originals(results, token):
    """Opcional. Archivar es reversible; este script nunca borra en GitHub."""
    done = [r for r, state, _ in results
            if state in ("migrado", "ya estaba") and not r["archived"]]
    if not done:
        return
    title("6. Originales en GitHub (opcional)")
    print("Puedes archivarlos: quedan en solo lectura y es reversible. Se archivarían:")
    for repo in done:
        print(f"  - {repo['full_name']}")
    print("Antes conviene revisar en Codeberg los issues, releases y wikis.")
    if input("Escribe ARCHIVAR para hacerlo, o ENTER para dejarlos igual: ") != "ARCHIVAR":
        print("Se quedan como están.")
        return
    for repo in done:
        try:
            github("PATCH", f"/repos/{repo['full_name']}", token, {"archived": True})
            ok(f"{repo['name']} archivado")
        except ApiError as e:
            err(f"{repo['name']}: {e}")


def main():
    parser = argparse.ArgumentParser(
        description="Migra tus repos de GitHub a Codeberg.")
    parser.add_argument("--dry-run", action="store_true",
                        help="muestra el plan sin cambiar nada")
    args = parser.parse_args()
    if not shutil.which("git"):
        sys.exit("Necesitas tener git instalado.")

    gh_token, gh_user = github_login()
    repos = choose(list_repos(gh_token))
    if not repos:
        sys.exit("No hay repos seleccionados.")
    show_plan(repos)
    if args.dry_run:
        print("\nModo prueba: no se ha cambiado nada.")
        return

    cb_token, cb_user = codeberg_login()
    metadata = ask("¿Copiar también issues, PRs, etiquetas, hitos y releases?")
    src_token = choose_source_token(repos, metadata, gh_token)
    if not ask(f"\n¿Migrar {len(repos)} repos a {CB}/{cb_user}?", False):
        sys.exit("Cancelado. No se ha migrado nada.")

    results = migrate_all(
        Migrator(gh_token, gh_user, cb_token, cb_user, metadata, src_token), repos)
    summary(results, len(repos))
    archive_originals(results, gh_token)
    if src_token and src_token != gh_token:
        warn("Recuerda borrar el token temporal de GitHub.")
    if len(results) < len(repos) or any(s in ("revisar", "falló") for _, s, _ in results):
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        sys.exit(f"Error de API: {e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelado.")
