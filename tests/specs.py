"""Checks requests against Apple's and Google's own API descriptions.

The descriptions are downloaded once into ~/.cache/app-publish/specs, or APP_PUBLISH_SPECS.
"""
import io, json, os, re, time, urllib.parse, urllib.request, zipfile
from pathlib import Path

CACHE = Path(os.environ.get("APP_PUBLISH_SPECS", Path.home() / ".cache/app-publish/specs"))
SOURCES = {
    "apple": "https://developer.apple.com/sample-code/app-store-connect/app-store-connect-openapi-specification.zip",
    "google": "https://androidpublisher.googleapis.com/$discovery/rest?version=v3",
}
_loaded = {}


def load(name):
    if name not in _loaded:
        file = CACHE / f"{name}.json"
        if not file.is_file():
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(SOURCES[name], timeout=120) as response:
                        data = response.read()
                    break
                except OSError:
                    if attempt == 2:
                        raise
                    time.sleep(5)
            if data[:2] == b"PK":
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    data = archive.read(next(n for n in archive.namelist() if n.endswith(".json") and "/" not in n))
            CACHE.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        _loaded[name] = json.loads(file.read_text())
    return _loaded[name]


def _schema(value, schema, schemas, where, wrong):
    """A small JSON schema check: types, required, enum, and no property the description doesn't know."""
    if "$ref" in schema:
        schema = {**schemas[schema["$ref"].split("/")[-1]], **{k: v for k, v in schema.items() if k != "$ref"}}
    if value is None:
        if not schema.get("nullable"):
            wrong.append(f"{where}: null is not allowed")
        return
    if "oneOf" in schema:
        tries = []
        for option in schema["oneOf"]:
            found = []
            _schema(value, option, schemas, where, found, prefix)
            if not found:
                return
            tries.append(found[0])
        return wrong.append(f"{where}: fits none of the allowed shapes ({tries[0]})")
    kind = schema.get("type")
    fits = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}.get(kind, object)
    # Google writes 64-bit numbers as strings.
    if not isinstance(value, fits) or isinstance(value, bool) and kind in ("integer", "number"):
        return wrong.append(f"{where}: expected {kind}, got {type(value).__name__}")
    if "enum" in schema and value not in schema["enum"]:
        wrong.append(f"{where}: {value!r} is not one of {schema['enum'][:8]}")
    if kind == "array":
        for index, item in enumerate(value):
            _schema(item, schema.get("items", {}), schemas, f"{where}[{index}]", wrong)
    if kind == "object":
        known, more = schema.get("properties"), schema.get("additionalProperties")
        for key in schema.get("required", []):
            if key not in value:
                wrong.append(f"{where}: {key} is required")
        for key, item in value.items():
            if known and key in known:
                _schema(item, known[key], schemas, f"{where}.{key}", wrong)
            elif isinstance(more, dict):
                _schema(item, more, schemas, f"{where}.{key}", wrong)
            elif known is not None:
                wrong.append(f"{where}: {key} is not in the description")


def apple(method, path, query, body):
    """Problems with one App Store Connect request, as a list of sentences."""
    spec = load("apple")
    for template, methods in spec["paths"].items():
        if re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", template), path) and (template == path or "{" in template):
            break
    else:
        return [f"Apple has no path {path}"]
    operation = methods.get(method.lower())
    if not operation:
        return [f"Apple has no {method} {template}"]
    wrong = []
    names = {p["name"] for p in operation.get("parameters", []) + methods.get("parameters", []) if p["in"] == "query"}
    # "cursor" comes from the link Apple gives for the next page.
    wrong += [f"{method} {template}: query {name} is not in the description" for name in query if name not in names and name != "cursor"]
    for parameter in operation.get("parameters", []):
        allowed = parameter.get("schema", {}).get("items", {}).get("enum")
        if allowed and parameter["name"] in query:
            wrong += [f"{method} {template}: {parameter['name']}={v} is not allowed" for v in query[parameter["name"]].split(",") if v not in allowed]
    content = operation.get("requestBody", {}).get("content", {}).get("application/json")
    if content:
        _schema(body, content["schema"], spec["components"]["schemas"], f"{method} {template} body", wrong)
    elif body not in (None, b"", {}):
        wrong.append(f"{method} {template} takes no body")
    return wrong


def _pattern(template):
    parts = re.split(r"(\{[^}]+\})", template)
    return re.compile("".join(".+" if p.startswith("{+") else "[^/:]+" if p.startswith("{") else re.escape(p) for p in parts))


def _google_methods(spec):
    if "_methods" not in spec:
        found = []

        def walk(resource):
            for method in resource.get("methods", {}).values():
                found.append((method["httpMethod"], _pattern("/" + method["path"]), method, False))
                simple = method.get("mediaUpload", {}).get("protocols", {}).get("simple", {}).get("path")
                if simple:
                    found.append((method["httpMethod"], _pattern(simple), method, True))
            for child in resource.get("resources", {}).values():
                walk(child)
        walk(spec)
        spec["_methods"] = found
    return spec["_methods"]


def google(method, path, query, body):
    """Problems with one Google Play Developer API request, as a list of sentences."""
    spec = load("google")
    matches = [(m, upload) for verb, pattern, m, upload in _google_methods(spec) if verb == method and pattern.fullmatch(path)]
    if not matches:
        return [f"Google has no {method} {path}"]
    found, upload = min(matches, key=lambda m: ("{+" in m[0]["path"], m[0]["path"].count("{")))
    wrong = [f"{found['id']}: query {name} is not in the description" for name in query
             if name not in found.get("parameters", {}) and name not in spec["parameters"]]
    for name, value in query.items():
        allowed = found.get("parameters", {}).get(name, {}).get("enum")
        if allowed and value not in allowed:
            wrong.append(f"{found['id']}: {name}={value} is not allowed")
    if upload:
        if not isinstance(body, bytes) or not body:
            wrong.append(f"{found['id']}: an upload needs the file as its body")
    elif "request" in found:
        _schema(body, found["request"], spec["schemas"], f"{found['id']} body", wrong)
    elif body not in (None, b"", {}):
        wrong.append(f"{found['id']} takes no body")
    return wrong


def check(calls):
    """Every problem in a list of recorded (method, url path with query, body) calls."""
    wrong = []
    for method, url, body in calls:
        parts = urllib.parse.urlsplit(url)
        query = dict(urllib.parse.parse_qsl(parts.query))
        if parts.path.startswith(("/v1/", "/v2/", "/v3/")):
            wrong += apple(method, parts.path, query, body)
        elif "androidpublisher" in parts.path:
            wrong += google(method, parts.path, query, body)
    return wrong
