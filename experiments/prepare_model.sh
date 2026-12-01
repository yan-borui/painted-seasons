#!/usr/bin/env bash
# Run inside the private experiment directory on the 4090 host.
set -euo pipefail
# For the remote forwarding setup, set HTTPS_PROXY and HTTP_PROXY to the tunnel.
# Git and curl accept lowercase proxy variables across platforms.
export https_proxy="${https_proxy:-${HTTPS_PROXY:-}}" http_proxy="${http_proxy:-${HTTP_PROXY:-}}"
if [[ ! -d ChordEdit/.git ]]; then git clone -q https://github.com/ChordEdit/ChordEdit.git ChordEdit; fi
git -C ChordEdit checkout -q a33d8cc26108851c6545b998c0e939006f89c9bd
model=https://huggingface.co/stabilityai/sd-turbo/resolve/b261bac6fd2cf515557d5d0707481eafa0485ec2
for item in scheduler/scheduler_config.json tokenizer/{merges.txt,special_tokens_map.json,tokenizer_config.json,vocab.json} {text_encoder,unet,vae}/config.json text_encoder/model.safetensors {unet,vae}/diffusion_pytorch_model.safetensors; do
  mkdir -p "sd-turbo/${item%/*}"
  if [[ ! -s sd-turbo/$item ]]; then
    curl --fail --location --silent --show-error --retry 2 --connect-timeout 15 --speed-limit 1024 --speed-time 45 -C - -o "sd-turbo/$item.partial" "$model/$item?download=true&rev=$(date +%s)"
    mv "sd-turbo/$item.partial" "sd-turbo/$item"
  fi
  echo "$item ready"
done
