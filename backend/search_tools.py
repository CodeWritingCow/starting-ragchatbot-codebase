from typing import Dict, Any, Optional, Protocol
from abc import ABC, abstractmethod
from vector_store import VectorStore, SearchResults


class Tool(ABC):
    """Abstract base class for all tools"""

    @abstractmethod
    def get_tool_definition(self) -> Dict[str, Any]:
        """Return Anthropic tool definition for this tool"""
        pass

    @abstractmethod
    def execute(self, **kwargs) -> str:
        """Execute the tool with given parameters"""
        pass


class CourseSearchTool(Tool):
    """Tool for searching course content with semantic course name matching"""

    def __init__(self, vector_store: VectorStore):
        self.store = vector_store
        self.last_sources = []  # Track sources from last search

    def get_tool_definition(self) -> Dict[str, Any]:
        """Return Anthropic tool definition for this tool"""
        return {
            "name": "search_course_content",
            "description": "Search course materials with smart course name matching and lesson filtering",
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "What to search for in the course content",
                    },
                    "course_name": {
                        "type": "string",
                        "description": "Course title (partial matches work, e.g. 'MCP', 'Introduction')",
                    },
                    "lesson_number": {
                        "type": "integer",
                        "description": "Specific lesson number to search within (e.g. 1, 2, 3)",
                    },
                },
                "required": ["query"],
            },
        }

    def execute(
        self,
        query: str,
        course_name: Optional[str] = None,
        lesson_number: Optional[int] = None,
    ) -> str:
        """
        Execute the search tool with given parameters.

        Args:
            query: What to search for
            course_name: Optional course filter
            lesson_number: Optional lesson filter

        Returns:
            Formatted search results or error message
        """
        # Clear sources from any earlier call so a failed or empty search records none
        self.last_sources = []

        # Use the vector store's unified search interface
        results = self.store.search(
            query=query, course_name=course_name, lesson_number=lesson_number
        )

        # Handle errors
        if results.error:
            return results.error

        # Handle empty results
        if results.is_empty():
            filter_info = ""
            if course_name:
                filter_info += f" in course '{course_name}'"
            if lesson_number is not None:
                filter_info += f" in lesson {lesson_number}"
            return f"No relevant content found{filter_info}."

        # Format and return results
        return self._format_results(results)

    def _format_results(self, results: SearchResults) -> str:
        """Format search results with course and lesson context.

        The text returned to the model carries no URLs; links are kept only in
        last_sources ({"text", "url"} dicts) for the UI to render as links.
        """
        formatted = []
        sources = []  # Track sources for the UI
        link_cache = (
            {}
        )  # (course_title, lesson_num) -> url, one catalog lookup per pair

        for doc, meta in zip(results.documents, results.metadata):
            course_title = meta.get("course_title", "unknown")
            lesson_num = meta.get("lesson_number")

            # Build context header
            header = f"[{course_title}"
            if lesson_num is not None:
                header += f" - Lesson {lesson_num}"
            header += "]"

            # Track source for the UI
            source_text = course_title
            if lesson_num is not None:
                source_text += f" - Lesson {lesson_num}"

            key = (course_title, lesson_num)
            if key not in link_cache:
                url = None
                if lesson_num is not None:
                    url = self.store.get_lesson_link(course_title, lesson_num)
                link_cache[key] = url or self.store.get_course_link(course_title)
            sources.append(
                {
                    "text": source_text,
                    "url": link_cache[key],
                    "course_title": course_title,
                    "lesson_number": lesson_num,
                }
            )

            formatted.append(f"{header}\n{doc}")

        # Store sources for retrieval
        self.last_sources = sources

        return "\n\n".join(formatted)


class CourseOutlineTool(Tool):
    """Tool for retrieving a course outline (title, link, lesson list) from the catalog"""

    def __init__(self, vector_store: VectorStore):
        self.store = vector_store
        self.last_sources = []  # Course-level source for the UI

    def get_tool_definition(self) -> Dict[str, Any]:
        """Return Anthropic tool definition for this tool"""
        return {
            "name": "get_course_outline",
            "description": "Get a course's outline: its title, link and complete lesson list (lesson numbers and titles)",
            "input_schema": {
                "type": "object",
                "properties": {
                    "course_title": {
                        "type": "string",
                        "description": "Course title (partial matches work, e.g. 'MCP', 'Introduction')",
                    }
                },
                "required": ["course_title"],
            },
        }

    def execute(self, course_title: str) -> str:
        """Return the course title, link and every lesson's number and title.

        Unlike content search, the course link is included in the text because
        outline answers must show it.
        """
        self.last_sources = []  # A lookup that finds no course records no source
        outline = self.store.get_course_outline(course_title)
        if not outline:
            return f"No course found matching '{course_title}'."

        title = outline["title"]
        link = outline["course_link"]
        lessons = outline["lessons"]

        lines = [
            f"Course Title: {title}",
            f"Course Link: {link or 'Not available'}",
            f"Lessons ({len(lessons)}):",
        ]
        lines += [f"Lesson {l['lesson_number']}: {l['lesson_title']}" for l in lessons]

        self.last_sources = [
            {
                "text": title,
                "url": link,
                "course_title": title,
                "lesson_number": None,
            }
        ]

        return "\n".join(lines)


class ToolManager:
    """Manages available tools for the AI"""

    def __init__(self):
        self.tools = {}
        self._query_sources = (
            []
        )  # Sources from every tool call since the last reset, in call order

    def register_tool(self, tool: Tool):
        """Register any tool that implements the Tool interface"""
        tool_def = tool.get_tool_definition()
        tool_name = tool_def.get("name")
        if not tool_name:
            raise ValueError("Tool must have a 'name' in its definition")
        self.tools[tool_name] = tool

    def get_tool_definitions(self) -> list:
        """Get all tool definitions for Anthropic tool calling"""
        return [tool.get_tool_definition() for tool in self.tools.values()]

    def execute_tool(self, tool_name: str, **kwargs) -> str:
        """Execute a tool by name with given parameters"""
        if tool_name not in self.tools:
            return f"Tool '{tool_name}' not found"

        tool = self.tools[tool_name]
        result = tool.execute(**kwargs)
        # A query can run several tools in sequence; keep every call's sources
        self._query_sources.extend(getattr(tool, "last_sources", None) or [])
        return result

    def get_last_sources(self) -> list:
        """Get sources from every tool call since the last reset, in call order"""
        return list(self._query_sources)

    def reset_sources(self):
        """Reset sources from all tools that track sources"""
        self._query_sources = []
        for tool in self.tools.values():
            if hasattr(tool, "last_sources"):
                tool.last_sources = []
