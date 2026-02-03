"""Codebase Indexer Service - Extracts architecture and key files from projects."""

import json
from pathlib import Path
from typing import Any

from src.config import Settings
from src.models.schemas import ProjectIndex


class IndexerService:
    """Service for indexing codebases to extract architecture patterns and key files."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def index_project(self, project_path: str) -> ProjectIndex:
        """Index a project directory to extract key information.

        Args:
            project_path: Path to the project root directory

        Returns:
            ProjectIndex with extracted information
        """
        path = Path(project_path)

        if not path.exists():
            raise ValueError(f"Project path does not exist: {project_path}")

        if not path.is_dir():
            raise ValueError(f"Project path is not a directory: {project_path}")

        index = ProjectIndex()

        # Read README
        index.readme_content = self._read_readme(path)

        # Read package.json or pyproject.toml
        index.package_json = self._read_package_json(path)

        # Detect tech stack
        index.tech_stack = self._detect_tech_stack(path, index.package_json)

        # Find key files
        index.key_files = self._find_key_files(path)

        # Generate architecture notes
        index.architecture_notes = self._generate_architecture_notes(path, index)

        return index

    def _read_readme(self, path: Path) -> str | None:
        """Read README file if it exists."""
        readme_names = ["README.md", "README.rst", "README.txt", "README"]

        for name in readme_names:
            readme_path = path / name
            if readme_path.exists():
                try:
                    return readme_path.read_text(encoding="utf-8")[:10000]  # Limit to 10KB
                except Exception:
                    pass

        return None

    def _read_package_json(self, path: Path) -> dict[str, Any] | None:
        """Read package.json or pyproject.toml."""
        # Try package.json (Node.js)
        package_json_path = path / "package.json"
        if package_json_path.exists():
            try:
                content = package_json_path.read_text(encoding="utf-8")
                return json.loads(content)
            except Exception:
                pass

        # Try pyproject.toml (Python)
        pyproject_path = path / "pyproject.toml"
        if pyproject_path.exists():
            try:
                import tomllib
                content = pyproject_path.read_text(encoding="utf-8")
                return tomllib.loads(content)
            except ImportError:
                # Python < 3.11
                pass
            except Exception:
                pass

        # Try Cargo.toml (Rust)
        cargo_path = path / "Cargo.toml"
        if cargo_path.exists():
            try:
                import tomllib
                content = cargo_path.read_text(encoding="utf-8")
                return tomllib.loads(content)
            except ImportError:
                pass
            except Exception:
                pass

        return None

    def _detect_tech_stack(
        self,
        path: Path,
        package_info: dict[str, Any] | None,
    ) -> list[str]:
        """Detect the technology stack of the project."""
        stack = []

        # Check for package manager files
        if (path / "package.json").exists():
            stack.append("Node.js")
            if (path / "yarn.lock").exists():
                stack.append("Yarn")
            elif (path / "pnpm-lock.yaml").exists():
                stack.append("pnpm")
            elif (path / "package-lock.json").exists():
                stack.append("npm")

        if (path / "pyproject.toml").exists() or (path / "setup.py").exists():
            stack.append("Python")

        if (path / "Cargo.toml").exists():
            stack.append("Rust")

        if (path / "go.mod").exists():
            stack.append("Go")

        # Check for frameworks
        if package_info:
            deps = {}
            deps.update(package_info.get("dependencies", {}))
            deps.update(package_info.get("devDependencies", {}))

            # JavaScript/TypeScript frameworks
            if "next" in deps:
                stack.append("Next.js")
            if "react" in deps:
                stack.append("React")
            if "vue" in deps:
                stack.append("Vue.js")
            if "express" in deps:
                stack.append("Express")
            if "fastify" in deps:
                stack.append("Fastify")
            if "typescript" in deps:
                stack.append("TypeScript")

            # Python frameworks (from pyproject.toml)
            project_deps = package_info.get("project", {}).get("dependencies", [])
            if isinstance(project_deps, list):
                deps_str = " ".join(project_deps).lower()
                if "fastapi" in deps_str:
                    stack.append("FastAPI")
                if "django" in deps_str:
                    stack.append("Django")
                if "flask" in deps_str:
                    stack.append("Flask")

        # Check for Docker
        if (path / "Dockerfile").exists() or (path / "docker-compose.yml").exists():
            stack.append("Docker")

        # Check for database configs
        if (path / "prisma").is_dir():
            stack.append("Prisma")
        if any(path.glob("**/alembic.ini")):
            stack.append("Alembic")

        return list(set(stack))  # Remove duplicates

    def _find_key_files(self, path: Path) -> list[str]:
        """Find key files in the project."""
        key_files = []

        # Entry points and config files
        patterns = [
            # JavaScript/TypeScript
            "src/index.ts",
            "src/index.js",
            "src/main.ts",
            "src/main.js",
            "src/app.ts",
            "src/app.js",
            "app/page.tsx",
            "pages/index.tsx",
            "pages/_app.tsx",
            # Python
            "src/main.py",
            "main.py",
            "app.py",
            "src/__init__.py",
            # Config files
            "tsconfig.json",
            ".env.example",
            "docker-compose.yml",
        ]

        for pattern in patterns:
            file_path = path / pattern
            if file_path.exists():
                key_files.append(pattern)

        # Find API routes
        for api_dir in ["src/api", "api", "src/routes", "routes", "app/api"]:
            api_path = path / api_dir
            if api_path.is_dir():
                for f in api_path.glob("*.py"):
                    key_files.append(str(f.relative_to(path)))
                for f in api_path.glob("*.ts"):
                    key_files.append(str(f.relative_to(path)))
                for f in api_path.glob("**/*.ts"):
                    if "route" in f.name or "api" in f.name:
                        key_files.append(str(f.relative_to(path)))

        # Find services
        for services_dir in ["src/services", "services", "lib/services"]:
            services_path = path / services_dir
            if services_path.is_dir():
                for f in services_path.glob("*.py"):
                    key_files.append(str(f.relative_to(path)))
                for f in services_path.glob("*.ts"):
                    key_files.append(str(f.relative_to(path)))

        # Find models/schemas
        for models_dir in ["src/models", "models", "src/schemas", "schemas"]:
            models_path = path / models_dir
            if models_path.is_dir():
                for f in models_path.glob("*.py"):
                    key_files.append(str(f.relative_to(path)))
                for f in models_path.glob("*.ts"):
                    key_files.append(str(f.relative_to(path)))

        return list(set(key_files))[:50]  # Limit to 50 files

    def _generate_architecture_notes(
        self,
        path: Path,
        index: ProjectIndex,
    ) -> str:
        """Generate architecture notes from indexed information."""
        notes = []

        if index.tech_stack:
            notes.append(f"Tech Stack: {', '.join(index.tech_stack)}")

        # Detect architecture pattern
        if (path / "src/api").is_dir() and (path / "src/services").is_dir():
            notes.append("Architecture: Layered (API -> Services)")

        if (path / "src/features").is_dir():
            notes.append("Architecture: Feature-based")

        if (path / "app").is_dir() and "Next.js" in index.tech_stack:
            notes.append("Architecture: Next.js App Router")

        # Count files
        py_files = list(path.glob("**/*.py"))
        ts_files = list(path.glob("**/*.ts")) + list(path.glob("**/*.tsx"))
        js_files = list(path.glob("**/*.js")) + list(path.glob("**/*.jsx"))

        if py_files:
            notes.append(f"Python files: {len(py_files)}")
        if ts_files:
            notes.append(f"TypeScript files: {len(ts_files)}")
        if js_files:
            notes.append(f"JavaScript files: {len(js_files)}")

        return "\n".join(notes) if notes else "No architecture notes generated"

    async def get_file_content(self, project_path: str, relative_path: str) -> str | None:
        """Read content of a file in the project."""
        path = Path(project_path) / relative_path

        if not path.exists():
            return None

        try:
            return path.read_text(encoding="utf-8")[:50000]  # Limit to 50KB
        except Exception:
            return None

    async def get_context_for_suggestion(
        self,
        project_path: str,
        index: ProjectIndex,
    ) -> str:
        """Build context string for Claude Code from project index."""
        context_parts = []

        # Add README
        if index.readme_content:
            context_parts.append(f"## README\n\n{index.readme_content[:5000]}")

        # Add architecture notes
        if index.architecture_notes:
            context_parts.append(f"## Architecture\n\n{index.architecture_notes}")

        # Add key file samples
        if index.key_files:
            context_parts.append("## Key Files\n")
            for file_path in index.key_files[:10]:  # Limit to 10 files
                content = await self.get_file_content(project_path, file_path)
                if content:
                    context_parts.append(f"### {file_path}\n```\n{content[:2000]}\n```")

        return "\n\n".join(context_parts)
