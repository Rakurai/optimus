"""Utility functions for creating Azure OpenAI clients.

Two approaches:
1. Direct Azure OpenAI — uses endpoint + Entra ID token (DefaultAzureCredential)
2. AI Project Client — uses AIProjectClient which returns a pre-configured OpenAI client
"""

import os

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import AsyncAzureOpenAI

AZURE_COGNITIVE_SERVICES_SCOPE = "https://cognitiveservices.azure.com/.default"


def get_openai_client_direct() -> AsyncAzureOpenAI:
    """Create an AsyncAzureOpenAI client using direct endpoint + Entra ID auth.

    Requires:
        - AZURE_OPENAI_ENDPOINT env var
        - AZURE_OPENAI_API_VERSION env var (defaults to 2024-12-01-preview)
        - Azure CLI login or managed identity for DefaultAzureCredential
    """
    credential = DefaultAzureCredential()
    token_provider = get_bearer_token_provider(credential, AZURE_COGNITIVE_SERVICES_SCOPE)

    client = AsyncAzureOpenAI(
        azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", ""),
        azure_ad_token_provider=token_provider,
        api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview"),
    )
    return client


def get_openai_client_from_project():
    """Create an OpenAI client via AIProjectClient (Azure AI Foundry).

    Requires:
        - AZURE_AI_PROJECT_ENDPOINT env var
        - Azure CLI login or managed identity for DefaultAzureCredential

    Returns a pre-configured OpenAI client — no api_version or endpoint needed.
    """
    credential = DefaultAzureCredential()
    project_client = AIProjectClient(
        endpoint=os.getenv("AZURE_AI_PROJECT_ENDPOINT"),
        credential=credential,
    )
    return project_client.get_openai_client()
