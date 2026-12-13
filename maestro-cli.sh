#!/bin/bash

# MAESTRO Direct CLI Helper Script
# This script provides direct document processing with live feedback

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Function to print colored output
print_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

print_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Pick the same compose files start.sh uses (GPU override only on an NVIDIA host
# with the container toolkit; CPU file otherwise), so running a CLI command
# never recreates the backend with a different GPU configuration.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "$FORCE_CPU_MODE" ] && [ -f "$SCRIPT_DIR/.env" ]; then
    FORCE_CPU_MODE=$(awk -F= '/^FORCE_CPU_MODE=/ { v = $2 } END { print v }' "$SCRIPT_DIR/.env" | tr -d '\r"'"'"' ')
    export FORCE_CPU_MODE
fi
source "$SCRIPT_DIR/detect_gpu.sh" > /dev/null
compose_args=(--project-directory "$SCRIPT_DIR")
for tok in $(get_compose_files); do
    if [ "$tok" = "-f" ]; then
        compose_args+=(-f)
    else
        compose_args+=("$SCRIPT_DIR/$tok")
    fi
done
dc() {
    docker compose "${compose_args[@]}" "$@"
}

# Function to check if Docker Compose is available
check_docker_compose() {
    if ! command -v docker &> /dev/null; then
        print_error "Docker is not installed or not in PATH"
        exit 1
    fi
    
    if ! docker compose version &> /dev/null; then
        print_error "Docker Compose is not available"
        exit 1
    fi
}

# Function to ensure backend is running
ensure_backend_running() {
    print_info "Checking if backend is running..."
    if ! dc ps backend | grep -q "Up"; then
        print_info "Starting backend service..."
        dc up -d --wait backend
    fi
}

# Function to run direct CLI command
run_direct_cli() {
    check_docker_compose
    ensure_backend_running
    dc --profile cli run --rm cli python cli_ingest.py "$@"
}

# Help function
show_help() {
    cat << EOF
MAESTRO Direct CLI Helper Script

This tool provides DIRECT document processing with live feedback, bypassing the background queue.
Documents are processed synchronously with real-time progress updates.

Usage: $0 <command> [options]

Commands:
  create-user <username> <password> [--full-name "Name"] [--admin]
    Create a new user account

  create-group <username> <group_name> [--description "Description"]
    Create a document group for a user

  list-groups [--user <username>]
    List document groups

  ingest <username> <document_directory> [--group <group_id>] [--force-reembed] [--device <device>] [--delete-after-success] [--batch-size <num>]
    DIRECTLY process documents with live feedback (PDF, Word, Markdown)
    - Supports PDF, Word (docx, doc), and Markdown (md, markdown) files
    - Shows real-time progress for each document
    - Processes documents synchronously (no background queue)
    - Documents are immediately available after processing
    - Documents added to user library (can be organized into groups later)
    - Optionally delete source files after successful processing
    - Control parallel processing with --batch-size (default: 5)

  status [--user <username>] [--group <group_id>]
    Check document processing status

  cleanup [--user <username>] [--status <status>] [--group <group_id>] [--confirm]
    Clean up documents with specific status (e.g., failed, error documents)
    - Remove failed or error documents from the database
    - Optionally filter by user and/or group
    - Use --confirm to skip confirmation prompt

  cleanup-cli [--dry-run] [--force]
    Clean up dangling CLI-ingested documents
    - Removes documents stuck with 'cli_processing' status (interrupted CLI ingestions)
    - Deletes associated files and vector store entries
    - Use --dry-run to see what would be deleted without making changes
    - Use --force to skip confirmation prompt

  search <username> <query> [--limit <num>]
    Search through documents for a specific user

  reset-db [--backup] [--force] [--stats] [--check]
    Reset ALL databases (main, AI, vector store) and document files
    CRITICAL: All databases must be reset together to maintain data consistency
    - --backup: Create timestamped backups before reset
    - --force: Skip confirmation prompts (DANGEROUS!)
    - --stats: Show database statistics only (don't reset)
    - --check: Check data consistency across databases only

  help
    Show this help message

Key Differences from Regular CLI:
  - DIRECT PROCESSING: Documents are processed immediately with live feedback
  - REAL-TIME PROGRESS: See each step of processing as it happens
  - NO QUEUE: Bypasses the background processor for immediate results
  - LIVE FEEDBACK: Timestamps, progress indicators, and detailed status updates

Examples:
  # Create a user and group
  $0 create-user researcher mypass123 --full-name "Research User"
  $0 create-group researcher "AI Papers" --description "Machine Learning Research"

  # Direct document processing with live feedback (no group)
  $0 ingest researcher ./documents

  # Process with specific group  
  $0 ingest researcher ./documents --group GROUP_ID

  # Process with specific GPU device
  $0 ingest researcher ./documents --device cuda:0

  # Force re-processing of existing documents
  $0 ingest researcher ./documents --force-reembed

  # Check status
  $0 status --user researcher

  # Database management
  $0 reset-db --stats                    # Show current database statistics
  $0 reset-db --check                    # Check data consistency
  $0 reset-db --backup                   # Reset with backup
  $0 reset-db --force                    # Reset without confirmation

For more detailed help on any command:
  $0 <command> --help

EOF
}

# Main script logic
if [ $# -eq 0 ]; then
    show_help
    exit 0
fi

case "$1" in
    "help"|"--help"|"-h")
        show_help
        ;;
    "create-user")
        shift
        if [ $# -lt 2 ]; then
            print_error "create-user requires username and password"
            echo "Usage: $0 create-user <username> <password> [--full-name \"Name\"] [--admin]"
            exit 1
        fi
        print_info "Creating user '$1'..."
        run_direct_cli create-user "$@"
        print_success "User creation command completed"
        ;;
    "create-group")
        shift
        if [ $# -lt 2 ]; then
            print_error "create-group requires username and group name"
            echo "Usage: $0 create-group <username> <group_name> [--description \"Description\"]"
            exit 1
        fi
        print_info "Creating group '$2' for user '$1'..."
        run_direct_cli create-group "$@"
        print_success "Group creation command completed"
        ;;
    "list-groups")
        shift
        print_info "Listing document groups..."
        run_direct_cli list-groups "$@"
        ;;
    "ingest")
        shift
        # Check for help flag
        if [[ "$1" == "--help" || "$1" == "-h" ]]; then
            run_direct_cli ingest --help
            exit 0
        fi
        
        if [ $# -lt 2 ]; then
            print_error "ingest requires username and document_directory"
            echo "Usage: $0 ingest <username> <document_directory> [--group <group_id>] [--force-reembed] [--device <device>] [--delete-after-success] [--batch-size <num>]"
            exit 1
        fi
        
        # Check if document directory exists and has supported files
        doc_dir="$2"
        if [ ! -d "$doc_dir" ]; then
            print_error "Document directory '$doc_dir' does not exist"
            exit 1
        fi
        
        # Count supported document types
        pdf_count=$(find "$doc_dir" -name "*.pdf" | wc -l)
        docx_count=$(find "$doc_dir" -name "*.docx" -o -name "*.doc" | wc -l)
        md_count=$(find "$doc_dir" -name "*.md" -o -name "*.markdown" | wc -l)
        total_count=$((pdf_count + docx_count + md_count))
        
        if [ "$total_count" -eq 0 ]; then
            print_warning "No supported document files found in '$doc_dir'"
            print_info "Supported formats: PDF, DOCX, DOC, MD, MARKDOWN"
            read -p "Continue anyway? (y/N): " -n 1 -r
            echo
            if [[ ! $REPLY =~ ^[Yy]$ ]]; then
                exit 0
            fi
        else
            print_info "Found $total_count supported document files in '$doc_dir':"
            if [ "$pdf_count" -gt 0 ]; then
                print_info "  - $pdf_count PDF files"
            fi
            if [ "$docx_count" -gt 0 ]; then
                print_info "  - $docx_count Word documents"
            fi
            if [ "$md_count" -gt 0 ]; then
                print_info "  - $md_count Markdown files"
            fi
        fi
        
        print_info "Starting DIRECT document processing for user '$1'..."
        print_warning "This will process documents immediately with live feedback"
        
        # Convert local path to container path
        container_path="/app/documents"
        if [[ "$doc_dir" == "./documents" || "$doc_dir" == "documents" ]]; then
            container_path="/app/documents"
        elif [[ "$doc_dir" == "./pdfs" || "$doc_dir" == "pdfs" ]]; then
            # Backwards compatibility - still support ./pdfs
            container_path="/app/pdfs"
        elif [[ "$doc_dir" == /* ]]; then
            print_warning "Using absolute path '$doc_dir' - make sure it's mounted in the container"
            container_path="$doc_dir"
        else
            print_warning "Converting relative path '$doc_dir' to '/app/documents'"
            container_path="/app/documents"
        fi
        
        # Replace the local path with container path for the CLI command
        args=("ingest" "$1" "$container_path")
        shift 2
        args+=("$@")
        
        run_direct_cli "${args[@]}"
        print_success "Direct document processing completed"
        print_info "All documents are now immediately available for search."
        ;;
    "status")
        shift
        print_info "Checking document processing status..."
        run_direct_cli status "$@"
        ;;
    "cleanup")
        shift
        print_info "Starting document cleanup..."
        run_direct_cli cleanup "$@"
        print_success "Cleanup command completed"
        ;;
    "cleanup-cli")
        shift
        print_info "Starting CLI document cleanup..."
        print_warning "This will remove all documents stuck in 'cli_processing' status"
        run_direct_cli cleanup-cli "$@"
        print_success "CLI cleanup completed"
        ;;
    "search")
        shift
        if [ $# -lt 2 ]; then
            print_error "search requires username and query"
            echo "Usage: $0 search <username> <query> [--limit <num>]"
            exit 1
        fi
        print_info "Searching documents for user '$1'..."
        run_direct_cli search "$@"
        ;;
    "reset-db")
        shift
        
        # Parse reset-db specific arguments
        BACKUP=false
        FORCE=false
        STATS=false
        CHECK=false
        
        for arg in "$@"; do
            case $arg in
                --backup)
                    BACKUP=true
                    ;;
                --force)
                    FORCE=true
                    ;;
                --stats)
                    STATS=true
                    ;;
                --check)
                    CHECK=true
                    ;;
                --help)
                    echo "Database Reset Command"
                    echo "Usage: $0 reset-db [OPTIONS]"
                    echo ""
                    echo "CRITICAL: All databases must be reset together to maintain data consistency!"
                    echo "This includes:"
                    echo "  • Main application database (users, chats, documents)"
                    echo "  • AI researcher database (extracted metadata)"
                    echo "  • ChromaDB vector store (embeddings and chunks)"
                    echo "  • All document files (PDFs, markdown, metadata)"
                    echo ""
                    echo "Options:"
                    echo "  --backup  Create timestamped backups before reset"
                    echo "  --force   Skip confirmation prompts (DANGEROUS!)"
                    echo "  --stats   Show database statistics only (don't reset)"
                    echo "  --check   Check data consistency across databases only"
                    echo "  --help    Show this help message"
                    echo ""
                    echo "Examples:"
                    echo "  $0 reset-db --stats     # Show current statistics"
                    echo "  $0 reset-db --check     # Check data consistency"
                    echo "  $0 reset-db --backup    # Reset with backup"
                    echo "  $0 reset-db --force     # Reset without confirmation"
                    exit 0
                    ;;
                *)
                    print_error "Unknown option for reset-db: $arg"
                    echo "Use '$0 reset-db --help' for usage information"
                    exit 1
                    ;;
            esac
        done
        
        print_warning "Database reset operates on ALL databases simultaneously!"
        print_info "This ensures data consistency across all storage systems."
        
        # Copy the reset script to the container
        print_info "Copying reset script to Docker container..."
        docker cp reset_databases.py maestro-backend:/app/reset_databases.py 2>/dev/null || {
            print_error "Failed to copy reset script to container. Is maestro-backend running?"
            print_info "Try starting the backend first: docker compose up -d backend"
            exit 1
        }
        
        # Build the command based on arguments
        CMD="python /app/reset_databases.py"
        if [ "$BACKUP" = true ]; then
            CMD="$CMD --backup"
        fi
        if [ "$FORCE" = true ]; then
            CMD="$CMD --force"
        fi
        if [ "$STATS" = true ]; then
            CMD="$CMD --stats"
        fi
        if [ "$CHECK" = true ]; then
            CMD="$CMD --check"
        fi
        
        # Execute the reset script inside the container
        print_info "Executing database operations inside Docker container..."
        
        # Check if container is running
        if docker ps --format '{{.Names}}' | grep -q '^maestro-backend$'; then
            # Container is running, use exec
            # Use -i for interactive input but handle TTY dynamically
            if [ -t 0 ]; then
                docker exec -it maestro-backend $CMD
            else
                docker exec -i maestro-backend $CMD
            fi
        else
            # Container exists but not running, use run
            print_warning "Backend container is not running. Starting temporary container..."
            docker run --rm -it \
                -v maestro-data:/app/ai_researcher/data \
                -v ./maestro_backend/data:/app/data \
                -w /app \
                maestro-backend \
                $CMD
        fi
        
        # Clean up - remove the script from container if it's running
        if docker ps --format '{{.Names}}' | grep -q '^maestro-backend$'; then
            docker exec maestro-backend rm -f /app/reset_databases.py 2>/dev/null || true
        fi
        
        if [ "$STATS" = false ] && [ "$CHECK" = false ]; then
            print_success "Database reset completed successfully!"
            print_info "Recommendation: Restart Docker containers for clean state:"
            print_info "  docker compose down && docker compose up -d"
        fi
        ;;
    *)
        print_error "Unknown command: $1"
        echo "Use '$0 help' to see available commands"
        exit 1
        ;;
esac
