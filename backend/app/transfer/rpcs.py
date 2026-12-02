"""가져오기·내보내기·다른 워크스페이스로 복제 RPC를 한 번에 등록한다(main.py는 이 모듈 하나만 import)."""
import app.transfer.imports  # noqa: F401  (importFiles·previewCsv·mergeCsv)
import app.transfer.move  # noqa: F401  (getMoveTargets·duplicateToSpace)
