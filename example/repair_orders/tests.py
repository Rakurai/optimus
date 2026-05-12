"""Simple smoke test for the AIProjectClient OpenAI connection."""

import os

from dotenv import load_dotenv
from utils import get_openai_client_from_project

load_dotenv()


def test_project_client_chat():
    """Send a simple 'hi' message to verify the client works."""
    model = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", "gpt-4o")
    client = get_openai_client_from_project()

    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": "hi"}],
        max_completion_tokens=50,
    )

    reply = response.choices[0].message.content
    print(f"Model: {model}")
    print(f"Response: {reply}")
    assert reply is not None and len(reply) > 0, "Expected a non-empty response"
    print("PASS")


if __name__ == "__main__":
    test_project_client_chat()
