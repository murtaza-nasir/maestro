#!/bin/bash

# Detect if GPU is available and which platform we're on
detect_gpu() {
    # Check if CPU mode is forced via environment variable
    if [[ "${FORCE_CPU_MODE}" == "true" ]]; then
        echo "cpu_forced"
        return
    fi
    
    # Check if we're on macOS
    if [[ "$OSTYPE" == "darwin"* ]]; then
        # macOS doesn't support NVIDIA Docker runtime but may support Metal
        echo "mac"
        return
    fi
    
    # Check for NVIDIA GPU on Linux/Windows
    if command -v nvidia-smi &> /dev/null && nvidia-smi -L &> /dev/null; then
        # Is the NVIDIA container runtime (nvidia-container-toolkit) registered with Docker?
        # `docker info` answers instantly; no image has to be pulled to find out.
        if docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -qi nvidia; then
            echo "nvidia"
            return
        fi
        # Fallback for CDI-style setups that do not list an "nvidia" runtime: only
        # probe if a CUDA image is already present locally (never pull one just to detect).
        if docker image inspect nvidia/cuda:12.9.1-base-ubuntu24.04 &> /dev/null \
            && docker run --rm --gpus all nvidia/cuda:12.9.1-base-ubuntu24.04 nvidia-smi &> /dev/null; then
            echo "nvidia"
            return
        fi
        # NVIDIA GPU detected but Docker cannot use it
        echo "nvidia_no_docker"
        return
    fi
    
    # Check for AMD GPU with ROCm support
    if command -v rocm-smi &> /dev/null; then
        # Check if ROCm is properly installed
        if rocm-smi --showid &> /dev/null; then
            echo "amd_rocm"
            return
        fi
    fi
    
    # Check for AMD GPU via lspci (fallback detection)
    if command -v lspci &> /dev/null; then
        if lspci | grep -i "VGA.*AMD\|Display.*AMD" &> /dev/null; then
            echo "amd_detected"
            return
        fi
    fi
    
    # No GPU support detected
    echo "cpu"
}

# Export the result
GPU_SUPPORT=$(detect_gpu)
echo "GPU_SUPPORT=$GPU_SUPPORT"

# Print the docker compose "-f" arguments matching a GPU_SUPPORT value (default: $GPU_SUPPORT).
# Values: nvidia | mac | cpu | cpu_forced | nvidia_no_docker | amd_rocm | amd_detected
# Only "nvidia" gets the GPU override; every other value (including cpu_forced
# and nvidia_no_docker, which are CPU runs on purpose) uses the CPU file.
get_compose_files() {
    case "${1:-$GPU_SUPPORT}" in
        nvidia)
            echo "-f docker-compose.yml -f docker-compose.gpu.yml"
            ;;
        *)
            echo "-f docker-compose.cpu.yml"
            ;;
    esac
}
