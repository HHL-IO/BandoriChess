"""Export the independent demo from an explicit list, never an entire workspace."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "": ".gitignore LICENSE README.md requirements.txt start.bat start_client.vbs play.py",
    ".github/workflows": "ci.yml",
    "client": (
        "__init__.py __main__.py api.py board_preview.py browser.py config.py diagnostics.py main.py "
        "lock.py paths.py payloads.py runner.py service.py theme.py webview.py"
    ),
    "client/ui": "__init__.py shell.py widgets.py winutil.py",
    "client/ui/pages": (
        "__init__.py data_page.py diagnostics_page.py history_page.py service_page.py settings_page.py"
    ),
    "bandori_chess": (
        "__init__.py companion.py game_session.py llm_api_compat.py llm_thinking.py "
        "local_voice.py openings.py personas.py relationship.py review_engine.py server.py settings.py table_mood.py tts.py web_models.py"
    ),
    "bandori_chess/static": "app.js index.html pieces.js styles.css web_actor.js",
    "docs": "arena-live.png banner.svg console-encore.png review-panel.png",
    "tests": (
        "test_archive_history.py test_board_preview.py test_chess.py test_client.py "
        "test_client_diagnostics.py test_client_lock.py "
        "test_client_runner.py test_client_service.py test_client_ui_smoke.py "
        "test_client_webview.py test_client_winutil.py test_warmup.py"
    ),
    "tools": "build_exe.py GameWindow.cs exe_entry.py portraits.py source_zip.py web_smoke.py",
    "web_stage": "build.mjs",
    "web_stage/public": "clock.js fflate.txt lucide.txt mochi.txt notices.txt runtime.js",
    "web_stage/public/lin": "atlas.png lin.moc3 lin.model3.json Idle.motion3.json Wave.motion3.json warm.exp3.json",
}


def main():
    target = ROOT / ".runtime" / "BandoriChess-source.zip"
    target.parent.mkdir(exist_ok=True)
    with ZipFile(target.with_suffix(".tmp"), "w", ZIP_DEFLATED) as archive:
        for folder, names in FILES.items():
            for name in names.split():
                path = ROOT / folder / name
                if path.resolve() != path or not path.is_file():
                    raise ValueError(f"Expected a regular project file: {path}")
                archive.write(path, Path("BandoriChess") / path.relative_to(ROOT))
    target.with_suffix(".tmp").replace(target)
    print(target)


if __name__ == "__main__":
    main()
