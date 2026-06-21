import os
from app.core.enums import Framework
from app.core.constants import FRAMEWORK_DETECTION_TABLE


class RepoScanner:
    def detect_framework(self, repo_dir: str) -> Framework:
        for filename, framework in FRAMEWORK_DETECTION_TABLE:
            if os.path.exists(os.path.join(repo_dir, filename)):
                return framework
        return Framework.UNKNOWN
