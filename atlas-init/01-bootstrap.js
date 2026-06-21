// MongoDB Atlas Local — vector search index bootstrap
// This script runs automatically when the container starts.
// It creates the vector search index on document_vectors.vector (384 dimensions,
// matching the all-MiniLM-L6-v2 embedding model used by the MCP service).

db = db.getSiblingDB("knowledge_transfer_db");

db.createCollection("document_vectors");
db.createCollection("whitelisted_repositories");
db.createCollection("agent_runs");
db.createCollection("handovers");

db.runCommand({
  createSearchIndexes: "document_vectors",
  indexes: [
    {
      name: "vector_index",
      type: "vectorSearch",
      definition: {
        fields: [
          {
            type: "vector",
            path: "vector",
            numDimensions: 384,
            similarity: "cosine",
          },
        ],
      },
    },
  ],
});

print("Bootstrap complete: vector_index created on document_vectors.vector (384 dims)");
