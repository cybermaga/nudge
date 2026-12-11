"""Validate dataset_seed/config.yaml and job_description.json against the Distil Labs schema rules.

Key sets, deprecated keys and cross-field rules mirror the Distil Labs configuration reference
(CLI 0.43 era). The platform itself is the final validator: `distil dataset create --data` rejects
an invalid bundle before any job starts. Exit code 0 = valid, 1 = invalid.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SEED = HERE / "dataset_seed"

ALLOWED = {
    "base": {"task", "visual_task", "enable_thinking", "variable_system_prompt", "student_model_name",
             "teacher_model_name", "random_seed", "llm_num_parallel_requests", "should_expand_dataset",
             "flexible_conversation_structure"},
    "tuning": {"learning_rate", "learning_rate_scheduler", "weight_decay", "warmup_ratio", "bf16", "lora_r",
               "lora_alpha_multiplier", "per_device_train_batch_size", "per_device_eval_batch_size",
               "num_train_epochs", "gradient_accumulation_steps", "enable_trainer_internal_eval", "logging_steps",
               "save_steps", "memory_optimized_training", "use_qlora", "max_completion_length",
               "rlvr_dataset_size", "rlvr_llm_as_a_judge_model_name", "rlvr_reward_metric",
               "rlvr_per_device_batch_size", "rlvr_num_generations", "rlvr_gradient_accumulation_steps",
               "rlvr_num_train_epochs", "rlvr_learning_rate", "rlvr_weight_decay", "rlvr_learning_rate_scheduler",
               "rlvr_scale_rewards", "rlvr_vllm_importance_sampling_mode", "rlvr_vllm_importance_sampling_clip_max",
               "rlvr_steps_per_generation", "rlvr_importance_sampling_level", "rlvr_epsilon", "rlvr_epsilon_high",
               "rlvr_overlong_punishment_cache", "rlvr_vllm_gpu_memory_utilization"},
    "evaluation": {"llm_as_a_judge_model_name"},
    "synthgen": {"train_generation_target", "test_generation_target", "use_traces_as_context",
                 "generation_in_single_call", "generation_iteration_size", "num_positive_exemplars_per_generation",
                 "num_unlabelled_exemplars_per_generation", "validation_max_total_length",
                 "validation_similarity_threshold", "validation_instructions", "teacher_temperature",
                 "teacher_max_tokens", "output_is_json", "mutators", "mutator_update_frequency",
                 "max_tool_calls_per_turn", "clean_training_targets"},
    "trace_processing": {"relabel", "relevance_filtering", "relevance_filtering_batch_size", "min_relevance_score",
                         "min_coherence_score", "num_train_relabelled", "num_test_relabelled", "observation_format",
                         "compress_job_description", "teacher_model_name", "relabelling_committee_models",
                         "committee_max_input_length"},
}
DEPRECATED = {
    ("synthgen", "generation_target"), ("trace_processing", "num_traces_as_training_base"),
    ("trace_processing", "max_unstructured"), ("trace_processing", "num_traces_as_testing_base"),
    ("trace_processing", "min_generated_examples"), ("trace_processing", "evaluate_original_model"),
    ("trace_processing", "convert_to_single_turn"), ("trace_processing", "remove_system_prompt_from_traces"),
    ("synthgen", "generation_per_unstructured_context"), ("synthgen", "num_distractor_context_blocks"),
    ("synthgen", "match_generated_distribution_to_seed"), ("synthgen", "num_negative_exemplars_per_generation"),
    ("evaluation", "batch_size"), ("evaluation", "num_few_shot_examples"), ("synthgen", "validation_max_answer_length"),
    ("synthgen", "parallel_llm_calls"), ("synthgen", "basic_mutators_to_use"), ("tuning", "use_lora"),
    ("tuning", "awq_quantize_tuned_model"), ("tuning", "train_eval_split"), ("tuning", "num_few_shot_examples_student"),
}
NON_REASONING_TEACHERS = {"Qwen3-235B-A22B-Instruct-2507", "Qwen3-480B-A35B-Coder", "Qwen2.5-VL-72B-Instruct"}
STUDENTS = {"Qwen3.5-0.8B", "Qwen3.5-2B", "Qwen3.5-4B", "Qwen3.5-9B"}
GLM_TEACHERS = {"zai.glm-5.3-low-thinking", "zai.glm-5.3-high-thinking", "zai.glm-5.3-flash-low-thinking",
                "zai.glm-5.3-flash-high-thinking", "zai.glm-5", "zai.glm-5-thinking", "zai.glm-5.2", "zai.glm-5.2-thinking",
                "openai.gpt-oss-20b", "openai.gpt-oss-20b-thinking", "openai.gpt-oss-120b", "openai.gpt-oss-120b-thinking"}
LORA_RANKS = {8, 16, 32, 64, 128, 256, 320, 512}
MUTATOR_FIELDS = {"name", "values", "method", "target_distribution", "description", "auto_detect_sample_size", "beta"}
QA_JOB_KEYS = {"task_description", "llm_as_a_judge_instructions", "synthetic_data_generation_instructions",
               "trace_processing_instructions"}


def validate(config: dict, job: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(config, dict):
        return ["config.yaml is not a mapping"]
    for section, body in config.items():
        if section not in ALLOWED:
            errors.append(f"unknown section: {section}")
            continue
        if not isinstance(body, dict):
            errors.append(f"section {section} is not a mapping")
            continue
        for key in body:
            if (section, key) in DEPRECATED:
                errors.append(f"deprecated/inert key: {section}.{key}")
            elif key not in ALLOWED[section]:
                errors.append(f"unknown key: {section}.{key}")
    base = config.get("base") or {}
    syn = config.get("synthgen") or {}
    tun = config.get("tuning") or {}
    if base.get("task") != "question-answering":
        errors.append("base.task must be question-answering for this project")
    if base.get("student_model_name") not in STUDENTS:
        errors.append(f"student not in the Qwen3.5 catalog: {base.get('student_model_name')}")
    teacher = base.get("teacher_model_name")
    if teacher not in GLM_TEACHERS:
        errors.append(f"teacher not in the expected GLM / GPT-OSS catalog: {teacher}")
    judge = (config.get("evaluation") or {}).get("llm_as_a_judge_model_name")
    if judge is not None and judge not in GLM_TEACHERS:
        errors.append(f"judge not in the expected catalog: {judge}")
    if teacher not in NON_REASONING_TEACHERS:
        t = syn.get("teacher_temperature", 0.7)
        if not isinstance(t, (int, float)) or not 0.5 <= t <= 0.7:
            errors.append("reasoning teacher requires synthgen.teacher_temperature in [0.5, 0.7]")
    if base.get("enable_thinking") not in (None, False):
        errors.append("enable_thinking must stay false (non-thinking student, matches the runtime contract)")
    if tun.get("lora_r", 64) not in LORA_RANKS:
        errors.append("tuning.lora_r must be a vLLM-servable rank")
    if syn.get("max_tool_calls_per_turn") not in (None, 0):
        errors.append("question-answering requires max_tool_calls_per_turn unset or 0")
    if syn.get("validation_instructions") == "":
        errors.append("synthgen.validation_instructions must not be an empty string")
    for key in ("test_generation_target", "train_generation_target"):
        v = syn.get(key)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            errors.append(f"synthgen.{key} must be a non-negative integer")
    names: set[str] = set()
    for i, m in enumerate(syn.get("mutators") or []):
        if not isinstance(m, dict):
            errors.append(f"mutator {i} is not a mapping")
            continue
        extra = set(m) - MUTATOR_FIELDS
        if extra:
            errors.append(f"mutator {i} unknown fields: {sorted(extra)}")
        if m.get("name") in names or not m.get("name"):
            errors.append(f"mutator {i} name missing or duplicate")
        names.add(m.get("name"))
        vals = m.get("values")
        if vals is not None and (not vals or not all(isinstance(v, str) for v in vals)):
            errors.append(f"mutator {i} values must be a non-empty list of strings")
        if vals is None and not m.get("description"):
            errors.append(f"mutator {i} needs values or a description")
    if not isinstance(job, dict):
        return errors + ["job_description.json is not an object"]
    extra = set(job) - QA_JOB_KEYS
    if extra:
        errors.append(f"job_description unknown keys for question-answering: {sorted(extra)}")
    if not str(job.get("task_description", "")).strip():
        errors.append("job_description.task_description is required")
    return errors


def main() -> int:
    config = yaml.safe_load((SEED / "config.yaml").read_text(encoding="utf-8"))
    job = json.loads((SEED / "job_description.json").read_text(encoding="utf-8"))
    stray = [p.name for p in SEED.glob("*.jsonl")]
    errors = validate(config, job)
    if stray:
        errors.append(f"hand-written data files present ({stray}); splits must come from Distil synthetic generation")
    if errors:
        print("INVALID")
        for e in errors:
            print(" -", e)
        return 1
    syn = config["synthgen"]
    print("VALID: config.yaml + job_description.json")
    print(f"  task={config['base']['task']} student={config['base']['student_model_name']} "
          f"teacher={config['base']['teacher_model_name']} temp={syn['teacher_temperature']}")
    print(f"  test_target={syn['test_generation_target']} train_target={syn['train_generation_target']} "
          f"mutators={[m['name'] for m in syn['mutators']]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
