# Lessons

What each agent has learned from people's judgments, kept so that it outlives the model
the agent runs on. Each lesson is a knowledge-hive memory entry
([format](../../knowledge-hive/DESIGN.md#agent-lessons)) in `<persona>/<slug>.md`, whose
`source` is the review item it came from, as `review item sha256:…`. The agent's passport
pins it in `pins.lessons`, with its digest and the eval cases that test it, and the
runners load it after the prompt files.

A lesson enters through a reviewed change, with the case proposed from the same item and
a new baseline that meets it ([Lessons that outlive the
model](../README.md#lessons-that-outlive-the-model)). No agent has one yet.
