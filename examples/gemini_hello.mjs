import "dotenv/config";
import { GoogleGenAI } from "@google/genai";

if (!process.env.GEMINI_API_KEY) {
  console.error("Set GEMINI_API_KEY in .env (see .env.example) before running.");
  process.exit(1);
}

const model = process.env.GEMINI_MODEL || "gemini-4-hydrogen";
const client = new GoogleGenAI({});

const interaction = await client.interactions.create({
  model,
  input: "Say hello from the Google Antigravity workspace in one short sentence.",
});

console.log(interaction.output_text);
