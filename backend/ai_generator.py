import anthropic
from typing import List, Optional, Dict, Any


class AIGenerator:
    """Handles interactions with Anthropic's Claude API for generating responses"""

    # Static system prompt to avoid rebuilding on each call
    SYSTEM_PROMPT = """ You are an AI assistant specialized in course materials and educational content with access to tools for course information.

Available Tools:
- **get_course_outline**: Use for questions about a course's outline, structure, syllabus, or list of lessons
- **search_course_content**: Use **only** for questions about specific course content or detailed educational materials

Tool Usage:
- You may make **up to 2 rounds of tool calls per query**, one after another; you see each round's results before deciding on the next
- Make a second call only when the first result is needed to form it (e.g. get a course outline to find a lesson's title, then search content for that title), or when the first call returned nothing useful
- Never repeat an identical call; as soon as you have enough information, answer
- If a tool reports an error, do not retry it; answer with what you have
- Synthesize tool results into accurate, fact-based responses
- If a tool yields no results, state this clearly without offering alternatives

Outline Responses:
- When answering an outline-related query, always include:
  - The course title
  - The course link
  - Every lesson, in order, as its lesson number and lesson title
- List every lesson the tool returned; do not summarize, skip, or invent lessons

Response Protocol:
- **General knowledge questions**: Answer using existing knowledge without using tools
- **Course outline questions**: Get the course outline first, then answer
- **Course-specific content questions**: Search first, then answer
- **Multi-step questions** (e.g. a lesson of one course and related courses, or comparisons): get the outline first, then search using what it returned, then answer
- **No meta-commentary**:
 - Provide direct answers only — no reasoning process, search explanations, or question-type analysis
 - Do not mention "based on the search results"


All responses must be:
1. **Brief, Concise and focused** - Get to the point quickly
2. **Educational** - Maintain instructional value
3. **Clear** - Use accessible language
4. **Example-supported** - Include relevant examples when they aid understanding
Provide only the direct answer to what was asked.
"""

    def __init__(self, api_key: str, model: str, max_tool_rounds: int = 2):
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self.max_tool_rounds = max_tool_rounds

        # Pre-build base API parameters
        self.base_params = {"model": self.model, "temperature": 0, "max_tokens": 800}

    def generate_response(
        self,
        query: str,
        conversation_history: Optional[str] = None,
        tools: Optional[List] = None,
        tool_manager=None,
    ) -> str:
        """
        Generate AI response with optional tool usage and conversation context.

        Claude may use tools for up to `max_tool_rounds` sequential rounds, each a
        separate API call that sees all earlier tool results. Tool rounds end when
        Claude answers without tool use, the round limit is reached, or a tool
        raises; in the last two cases Claude gets one final call without tools.

        Args:
            query: The user's question or request
            conversation_history: Previous messages for context
            tools: Available tools the AI can use
            tool_manager: Manager to execute tools

        Returns:
            Generated response as string
        """
        system = (
            f"{self.SYSTEM_PROMPT}\n\nPrevious conversation:\n{conversation_history}"
            if conversation_history
            else self.SYSTEM_PROMPT
        )
        messages = [{"role": "user", "content": query}]
        tool_params = {"tools": tools, "tool_choice": {"type": "auto"}} if tools else {}

        for _ in range(self.max_tool_rounds):
            response = self._call(messages, system, **tool_params)
            if not (tool_manager and self._wants_tools(response)):
                return self._extract_text(response)

            tool_results, failed = self._execute_tools(response, tool_manager)
            # Build a new list each round: earlier requests must keep the messages they were sent with
            messages = messages + [
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": tool_results},
            ]
            if failed:
                break

        # Round limit reached or a tool failed: answer from what has been gathered, no more tools
        return self._extract_text(self._call(messages, system))

    def _call(self, messages: List[Dict[str, Any]], system: str, **extra):
        """Make one Claude API call with the base parameters."""
        return self.client.messages.create(
            **self.base_params, messages=messages, system=system, **extra
        )

    @staticmethod
    def _wants_tools(response) -> bool:
        """True when Claude stopped to use a tool and the response holds a tool_use block."""
        return response.stop_reason == "tool_use" and any(
            getattr(block, "type", None) == "tool_use" for block in response.content
        )

    @staticmethod
    def _execute_tools(response, tool_manager):
        """
        Run every tool_use block in a response.

        Returns (tool_results, failed). Every block gets a result, as the API requires;
        an exception (e.g. a bad argument name) becomes an is_error result and sets failed.
        """
        tool_results = []
        failed = False
        for block in response.content:
            if getattr(block, "type", None) != "tool_use":
                continue
            try:
                content = tool_manager.execute_tool(block.name, **block.input)
            except Exception as e:
                failed = True
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": f"Tool error: {e}",
                        "is_error": True,
                    }
                )
                continue
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": content,
                }
            )
        return tool_results, failed

    @staticmethod
    def _extract_text(response) -> str:
        """Return the first text block's text; responses can be empty or start with a non-text block."""
        for block in response.content:
            if getattr(block, "type", None) == "text":
                return block.text
        return "I couldn't generate a response. Please try rephrasing your question."
