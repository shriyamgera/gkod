"""The classic-ML model (ML-1): no language model. A structure classifier picks the kind of part from the request, a
number tagger gives each number in the request to a named size, the sizes the request leaves out take the train
median, and the generator's own serializer (datagen `tree-code`) writes the code. Trained on v1 train and v1-ext only,
tuned on the practice set, never on dev. See ml/README.md, "The classic-ML model"."""
