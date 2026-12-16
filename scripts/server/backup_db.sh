#!/bin/bash

# this WILL NOT work from within the container (no pg_dump)
# scheduled with a cronjob

BACKUP_FOLDER=/mnt/nas/Backups/home_assistant_db/
# a hidden name while it's written, so the folder sensor neither lists it nor takes it for the latest
BACKUP_TEMP_FILE=${BACKUP_FOLDER}.homeassistant_in_progress.dump.gz
DAYSTOKEEP=0  # set to 0 to keep it forever.
BACKUP_WEBHOOK=http://localhost:8123/api/webhook/server_backup_finished
BACKUP_FAILED_WEBHOOK=http://localhost:8123/api/webhook/server_backup_failed

/usr/bin/echo "[i] Using backup folder: $BACKUP_FOLDER"

log() {
    if [ "${DEBUG}" == "true" ] || [ "${1}" != "d" ]; then
        /usr/bin/echo "[${1}] ${2}"
        if [ "${3}" != "" ]; then
            # every error stops the backup, so each one is reported to ha straight away
            /usr/bin/curl -s -X POST --data-urlencode "backup=db" --data-urlencode "reason=${2}" "${BACKUP_FAILED_WEBHOOK}" > /dev/null
            exit ${3}
        fi
    fi
}

# guard: check for mounted file system
if [[ "$(/usr/bin/stat --file-system --format=%T $BACKUP_FOLDER)" != "smb2" ]]; then
    log e "Backup folder not found. Is your drive mounted and does the path exist?" 1
fi

# backup
log i "Creating backup"
# pipefail, so a failed pg_dump fails the backup and not only a failed gzip
# nice and ionice apply to one command each, so both sides of the pipe get them;
# gzip's default level, as -9 costs much more cpu for little space
set -o pipefail
PGPASSWORD=homeassistant nice -n 19 ionice -c3 /usr/bin/pg_dump -U homeassistant -h localhost homeassistant | nice -n 19 ionice -c3 /usr/bin/gzip > "${BACKUP_TEMP_FILE}" || { /usr/bin/rm -f "${BACKUP_TEMP_FILE}"; log e "The database dump failed." 1; }
# stamped once it's written, so the name gives the time the backup finished
BACKUP_FILE=${BACKUP_FOLDER}homeassistant_$(/usr/bin/date -u +"%Y%m%d_%H%M%S").dump.gz
/usr/bin/mv "${BACKUP_TEMP_FILE}" "${BACKUP_FILE}" || log e "Failed to name the finished backup." 1
log i "Backup complete: ${BACKUP_FILE}"

# tells ha the backup is done, so it reads the folder now instead of at the next hour;
# a failed backup is deleted, so the folder never shows it as the latest
/usr/bin/curl -s -X POST "${BACKUP_WEBHOOK}" > /dev/null || log w "Couldn't tell Home Assistant about the backup."

# purge
if [ "${DAYSTOKEEP}" = 0 ]; then
    log i "Keeping all files no pruning set"
else
    log i "Deleting backups older than ${DAYSTOKEEP} day(s)"
    OLDFILES=$(/usr/bin/find ${BACKUP_FOLDER} -mindepth 1 -mtime +${DAYSTOKEEP} -delete -print)
    if [ ! -z "${OLDFILES}" ]; then
        log i "Found the following old files:"
        /usr/bin/echo "${OLDFILES}"
    fi
fi

