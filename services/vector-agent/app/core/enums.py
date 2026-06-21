from enum import Enum


class Framework(str, Enum):
    ANGULAR = "Angular"
    NESTJS = "NestJS"
    NEXTJS = "Next.js"
    NUXT = "Nuxt"
    JAVA = "Java"
    JAVA_KOTLIN = "Java/Kotlin"
    PYTHON = "Python"
    NODEJS = "Node.js"
    UNKNOWN = "unknown"


class ProjectType(str, Enum):
    UI_APP = "UI_APP"
    BACKEND_APP = "BACKEND_APP"
    LIB = "LIB"
    CLI = "CLI"
    INFRA = "INFRA"
    DATA_PIPELINE = "DATA_PIPELINE"
    MONOREPO = "MONOREPO"


class OriginType(str, Enum):
    GIT = "GIT"
    JIRA = "JIRA"
    BACKSTAGE = "BACKSTAGE"
