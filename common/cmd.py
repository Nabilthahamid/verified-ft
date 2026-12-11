"""One place that builds the trainer command, so the user's PC and the server's replay pass the same arguments."""
import sys

TRAINER_ARGS = ("steps", "batch_size", "lr", "lora_r", "lora_alpha", "target_modules", "max_len", "ckpt_every")


def trainer_cmd(trainer, model_dir, data, rows_file, seed, out, device, settings):
    cmd = [sys.executable, trainer, "--model-dir", model_dir, "--data", data, "--rows", rows_file,
           "--seed", seed, "--out", out, "--device", device]
    for k in TRAINER_ARGS:
        if k in settings:
            cmd += [f"--{k.replace('_', '-')}", str(settings[k])]
    return cmd
