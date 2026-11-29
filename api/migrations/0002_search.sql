-- Search by meaning over the parts library (29 Nov): which model made each embedding, and an HNSW index for
-- cosine distance, the order GET /search reads in.
ALTER TABLE parts ADD COLUMN embedding_model text;
ALTER TABLE parts ADD CONSTRAINT parts_embedding_model_check CHECK ((embedding IS NULL) = (embedding_model IS NULL));
CREATE INDEX parts_embedding_idx ON parts USING hnsw (embedding vector_cosine_ops);
