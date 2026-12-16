#!/bin/sh

# Paths
BACKUP_FOLDER=/mnt/nas/Backups/home_assistant/
# a hidden name while it's written, so the folder sensor neither lists it nor takes it for the latest
BACKUP_TEMP_FILE="${BACKUP_FOLDER}.hass-config_in_progress.tar.gz"
BACKUP_LOCATION=/config  # Adjusted for the Docker mount
# runs inside the container, so ha is on localhost
BACKUP_WEBHOOK=http://localhost:8123/api/webhook/server_backup_finished
BACKUP_FAILED_WEBHOOK=http://localhost:8123/api/webhook/server_backup_failed
DAYSTOKEEP=0  # Set to 0 to keep backups forever

# Logging function
log() {
    LEVEL=$1
    MESSAGE=$2
    EXITCODE=$3

    if [ "$DEBUG" = "true" ] || [ "$LEVEL" != "d" ]; then
        echo "[$LEVEL] $MESSAGE"
        if [ -n "$EXITCODE" ]; then
            # every error stops the backup, so each one is reported to ha straight away
            curl -s -X POST --data-urlencode "backup=config" --data-urlencode "reason=$MESSAGE" "$BACKUP_FAILED_WEBHOOK" > /dev/null
            exit "$EXITCODE"
        fi
    fi
}

# Guard: backup folder exists and is writable
if [ ! -d "$BACKUP_FOLDER" ] || [ ! -w "$BACKUP_FOLDER" ]; then
    log e "Backup folder not found or not writable. Is your drive mounted and path correct?" 1
fi

# Guard: backup source exists
if [ ! -d "$BACKUP_LOCATION" ]; then
    log e "Home Assistant folder to back up not found. Is the path correct?" 1
fi

# Backup process
cd "$BACKUP_LOCATION" || log e "Failed to enter backup location." 1
log i "Creating backup..."
# tar's last line of output is the reason it failed;
# niced to the lowest cpu priority, as the container has no ionice for the disk
if ! TAR_OUTPUT=$(nice -n 19 tar --exclude="home-assistant.db" \
    --exclude="home-assistant_v2.db" \
    --exclude="*.log" \
    --exclude="*.log.*" \
    -czf "$BACKUP_TEMP_FILE" . 2>&1); then
    rm -f "$BACKUP_TEMP_FILE"
    log e "$(echo "$TAR_OUTPUT" | tail -n 1)" 1
fi
# stamped once it's written, so the name gives the time the backup finished
BACKUP_FILE="${BACKUP_FOLDER}hass-config_$(date -u +"%Y%m%d_%H%M%S").tar.gz"
mv "$BACKUP_TEMP_FILE" "$BACKUP_FILE" || log e "Failed to name the finished backup." 1
log i "Backup complete: $BACKUP_FILE"

# tells ha the backup is done, so it reads the folder now instead of at the next hour;
# a failed backup is deleted, so the folder never shows it as the latest
curl -s -X POST "$BACKUP_WEBHOOK" > /dev/null || log w "Couldn't tell Home Assistant about the backup."

# Purge old backups
if [ "$DAYSTOKEEP" -eq 0 ]; then
    log i "Keeping all files; no pruning set."
else
    log i "Deleting backups older than $DAYSTOKEEP day(s)..."
    OLDFILES=$(find "$BACKUP_FOLDER" -mindepth 1 -mtime +"$DAYSTOKEEP" -delete -print)
    if [ -n "$OLDFILES" ]; then
        log i "Deleted the following old files:"
        echo "$OLDFILES"
    fi
fi

