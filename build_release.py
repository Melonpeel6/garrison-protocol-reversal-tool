"""Build a portable Windows EXE and clean release/source archives."""
from datetime import datetime
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import zipfile

from app_paths import APP_NAME, APP_VERSION

BASE = Path(__file__).resolve().parent


def collect_notices(destination):
    destination.mkdir(parents=True, exist_ok=True)
    records = []
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata.get('Name', 'unknown')
        version = distribution.version
        license_text = distribution.metadata.get('License-Expression') or distribution.metadata.get('License', 'See bundled files')
        records.append(f'{name} {version}\n{license_text[:200]}\n')
        safe = ''.join(c if c.isalnum() or c in '-_.' else '_' for c in name)
        for entry in distribution.files or []:
            lower = str(entry).lower()
            if '.dist-info' not in lower or not any(s in Path(str(entry)).name.lower() for s in ('license', 'copying', 'notice')):
                continue
            source = Path(distribution.locate_file(entry))
            if source.is_file():
                target = destination/safe/str(entry).split('.dist-info/', 1)[-1]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        if len(license_text) > 200:
            target = destination/safe/'LICENSE_FROM_METADATA.txt'
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(license_text, encoding='utf-8')
    (destination/'THIRD_PARTY_NOTICES.txt').write_text('\n'.join(sorted(records)), encoding='utf-8')
    # Include notices for the Python/Tcl runtime and DLLs supplied by Conda.
    prefix = Path(sys.base_prefix)
    runtime_packages = {'python', 'tk', 'bzip2', 'libffi', 'expat', 'libexpat',
                        'mpdecimal', 'libmpdec', 'zlib', 'libzlib', 'xz', 'liblzma'}
    for record in (prefix/'conda-meta').glob('*.json'):
        data = json.loads(record.read_text(encoding='utf-8'))
        if data.get('name') not in runtime_packages:
            continue
        folder = destination/('runtime_'+data['name'])
        for filename in data.get('files', []):
            if 'licen' in filename.lower() or 'copying' in filename.lower():
                source = prefix/filename
                if source.is_file():
                    folder.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, folder/source.name)
        cached = Path(data.get('link', {}).get('source', ''))/'info'/'licenses'
        if cached.is_dir():
            for source in cached.rglob('*'):
                if source.is_file():
                    target = folder/source.relative_to(cached)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)


def archive_folder(folder, archive):
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for path in sorted(folder.rglob('*')):
            if path.is_file():
                output.write(path, path.relative_to(folder))


def main():
    output = BASE/'release'
    output.mkdir(exist_ok=True)
    staging = BASE/'build'/('release_stage_'+uuid.uuid4().hex[:8])
    staging.mkdir(parents=True)
    notices = staging/'third_party_licenses'
    collect_notices(notices)
    args = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
            '--name', APP_NAME, '--distpath', str(BASE/'dist'), '--workpath', str(BASE/'build'/'pyinstaller'),
            '--specpath', str(BASE/'build'), '--icon', str(BASE/'resources'/'app.ico'),
            '--version-file', str(BASE/'resources'/'version_info.txt'),
            '--collect-all', 'rapidocr', '--collect-all', 'onnxruntime',
            '--add-data', str(BASE/'resources')+os.pathsep+'resources',
            '--add-data', str(BASE/'LICENSE')+os.pathsep+'.',
            '--add-data', str(notices)+os.pathsep+'third_party_licenses']
    # A venv backed by Conda does not expose its Library/bin to PyInstaller.
    # Bundle the standard-library dependencies explicitly when present.
    conda_bin = Path(sys.base_prefix)/'Library'/'bin'
    for name in ('libbz2.dll', 'libmpdec-4.dll', 'libexpat.dll', 'ffi.dll', 'tcl86t.dll', 'tk86t.dll'):
        path = conda_bin/name
        if path.exists():
            args += ['--add-binary', str(path)+os.pathsep+'.']
    for module in ('torch', 'paddle', 'openvino', 'tensorflow', 'matplotlib', 'scipy', 'IPython', 'pytest', 'PyQt5', 'PySide6'):
        args += ['--exclude-module', module]
    args += [str(BASE/'wuyou_helper.py')]
    if '--package-only' not in sys.argv:
        subprocess.run(args, check=True, cwd=BASE)
    executable = BASE/'dist'/(APP_NAME+'.exe')
    report = BASE/'build'/'exe_selftest.json'
    subprocess.run([str(executable), '--self-test', '--report', str(report)], check=True, cwd=BASE, timeout=120)
    checks = json.loads(report.read_text(encoding='utf-8'))
    if not checks.get('ok') or checks.get('version') != APP_VERSION:
        raise RuntimeError('Frozen self-test failed: '+str(checks))
    shutil.copy2(executable, staging/executable.name)
    shutil.copy2(BASE/'README.md', staging/'使用说明.md')
    shutil.copy2(BASE/'LICENSE', staging/'LICENSE')
    shutil.copytree(BASE/'docs', staging/'docs')
    if (BASE/'docs/usage.md').exists():
        shutil.copy2(BASE/'docs/usage.md', staging/'使用流程.md')
    presets = BASE/'resources/preset_templates'
    templates = None
    if presets.exists():
        shutil.copytree(presets, staging, dirs_exist_ok=True)
        templates = output/f'{APP_NAME}-v{APP_VERSION}-templates.zip'
        archive_folder(presets, templates)
    portable = output/f'{APP_NAME}-v{APP_VERSION}-win64.zip'
    archive_folder(staging, portable)
    # Source archive is an allowlist: never include personal profiles, logs or screenshots.
    source = output/f'{APP_NAME}-v{APP_VERSION}-source.zip'
    with zipfile.ZipFile(source, 'w', zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(BASE.glob('*.py')):
            bundle.write(path, path.name)
        for name in ('README.md', 'LICENSE', '.gitignore', 'requirements.txt', 'requirements-build.txt', 'requirements-lock.txt', 'start.cmd'):
            bundle.write(BASE/name, name)
        for folder in ('resources', 'tests/fixtures', 'docs'):
            for path in sorted((BASE/folder).rglob('*')):
                if path.is_file():
                    bundle.write(path, path.relative_to(BASE))
    local = BASE/executable.name
    try:
        shutil.copy2(executable, local)
    except PermissionError:
        local = BASE/f'{APP_NAME}-v{APP_VERSION}-{datetime.now():%H%M%S}.exe'
        shutil.copy2(executable, local)
    artifacts = [executable, portable, source]+([templates] if templates else [])
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in artifacts}
    (output/'SHA256SUMS.txt').write_text('\n'.join(f'{digest}  {name}' for name, digest in hashes.items())+'\n', encoding='utf-8')
    (output/'release_manifest.json').write_text(json.dumps({
        'version': APP_VERSION, 'exe': str(local), 'portable_zip': str(portable), 'source_zip': str(source),
        'templates_zip': str(templates) if templates else None,
        'self_test_ok': True, 'sha256': hashes}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'exe': str(local), 'zip': str(portable), 'source': str(source), 'size_mb': round(executable.stat().st_size/1024/1024, 1)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
