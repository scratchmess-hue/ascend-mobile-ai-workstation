import os
import sys
from dotenv import load_dotenv
from google import genai

load_dotenv()


def main() -> None:
    if not os.getenv("GEMINI_API_KEY"):
        print("Set GEMINI_API_KEY in .env (see .env.example) before running.", file=sys.stderr)
        sys.exit(1)

    model = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
    client = genai.Client()
    interaction = client.interactions.create(
        model=model,
        input="Say hello from the Google Antigravity workspace in one short sentence.",
    )
    print(interaction.output_text)


if __name__ == "__main__":
    main()
