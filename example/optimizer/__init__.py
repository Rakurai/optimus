"""Optimizer sub-workflow for the repair order extraction pipeline.

A graph workflow that evaluates and improves the system prompt used by the
extraction workflow. Each iteration: eval → diagnose → load history → propose → evaluate candidate → promote/reject.
"""
