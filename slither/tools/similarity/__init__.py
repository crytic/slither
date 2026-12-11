def load_model(path: str):
    """Load a FastText model from disk."""
    from slither.tools.similarity.model import load_model as load_fasttext_model

    return load_fasttext_model(path)
