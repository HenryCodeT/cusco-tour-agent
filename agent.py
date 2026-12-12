"""Cusco Tours Agent — minimal RAG agent on Amazon Bedrock AgentCore Runtime.

Flow: AgentCore Runtime -> this entrypoint -> Bedrock Knowledge Base (RetrieveAndGenerate)
      -> Claude on Amazon Bedrock -> answer + source documents.
"""
import os

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp

app = BedrockAgentCoreApp()
kb_client = boto3.client("bedrock-agent-runtime", region_name=os.getenv("AWS_REGION", "us-east-1"))

KB_ID = os.environ["KB_ID"]          # Bedrock Knowledge Base ID
MODEL_ARN = os.environ["MODEL_ARN"]  # Claude model or inference-profile ARN


def sources_from(citations):
    """Unique S3 URIs of the documents the answer was grounded on."""
    uris = []
    for citation in citations or []:
        for ref in citation.get("retrievedReferences", []):
            uri = ref.get("location", {}).get("s3Location", {}).get("uri")
            if uri and uri not in uris:
                uris.append(uri)
    return uris


@app.entrypoint
def invoke(payload):
    question = (payload or {}).get("prompt", "").strip()
    if not question:
        return {"error": "Send a JSON payload like {\"prompt\": \"your question\"}"}

    request = {
        "input": {"text": question},
        "retrieveAndGenerateConfiguration": {
            "type": "KNOWLEDGE_BASE",
            "knowledgeBaseConfiguration": {"knowledgeBaseId": KB_ID, "modelArn": MODEL_ARN},
        },
    }
    # Optional: pass back the session_id from a previous answer to ask follow-up questions.
    if payload.get("session_id"):
        request["sessionId"] = payload["session_id"]

    response = kb_client.retrieve_and_generate(**request)
    return {
        "answer": response["output"]["text"],
        "sources": sources_from(response.get("citations")),
        "session_id": response.get("sessionId"),
    }


if __name__ == "__main__":
    app.run()  # local server on http://localhost:8080/invocations
