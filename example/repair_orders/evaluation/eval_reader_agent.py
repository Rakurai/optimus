import os
import subprocess
import sys
from pathlib import Path

from agent_framework import Agent, Skill, SkillScript, SkillsProvider
from agent_framework_foundry import FoundryChatClient
from azure.identity.aio import AzureCliCredential

from dotenv import load_dotenv

load_dotenv()


def my_runner(skill: Skill, script: SkillScript, args: dict | None = None) -> str:
    """Run a file-based script as a subprocess."""
    cmd = [sys.executable, str(Path(skill.path) / script.path)]
    if args:
        for key, value in args.items():
            if value is not None:
                cmd.extend([f"--{key}", str(value)])
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return result.stdout.strip()


# Discover skills from the 'eval-optimizer' directory
skills_provider = SkillsProvider(
    skill_paths=Path(__file__).parent,
    script_runner=my_runner,
)

# Create an agent with the skills provider
client = FoundryChatClient(
    project_endpoint=os.getenv("AZURE_AI_PROJECT_ENDPOINT"),
    model=os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME"),
    credential=AzureCliCredential(),
)

agent = Agent(
    client=client,
    name="Eval Interpretation Agent",
    instructions=(
        "You are an evaluation analyst for a document extraction pipeline. "
        "Use the provided eval-optimizer skill to interpret evaluation results. "
        "Follow the skill's optimization workflow (triage → failure clusters → per-field → directives). "
        "Respond with ONLY valid JSON matching this schema:\n"
        "{\n"
        '  "directives": [\n'
        "    {\n"
        '      "priority": 1,\n'
        '      "target": "<executor or prompt section causing the issue>",\n'
        '      "issue": "<concise description of what is failing>",\n'
        '      "action": "<specific fix to apply>",\n'
        '      "evidence": {"affected_fields": <N>, "sample_failure": {"field": "...", "predicted": "...", "expected": "..."}}\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Do not wrap in markdown code fences. Output raw JSON only."
    ),
    context_providers=[skills_provider],
)

if __name__ == "__main__":
    import asyncio
    import json

    REPORT_PATH = Path(__file__).parent / "latest_report.json"

    async def main():
        if not REPORT_PATH.exists():
            print(f"No report found at {REPORT_PATH}. Run test_run.py first.")
            sys.exit(1)

        with open(REPORT_PATH) as f:
            report = json.load(f)

        eval_result = json.dumps(report, indent=2)
        print("--- Loaded Evaluation Report ---")
        print(eval_result)

        # Pass the report to the agent for interpretation
        session = agent.create_session()
        response = await agent.run(eval_result, session=session)
        print("\n--- Agent Interpretation ---")
        print(response.text)

        # save response to a file
        interpretation_path = Path(__file__).parent / "latest_interpretation.json"
        with open(interpretation_path, "w") as f:
            f.write(response.text)
        print(f"\nInterpretation saved to {interpretation_path}")

    asyncio.run(main())