// Consolidated freshness checks for host-side cronjobs running on maybelle.
// Replaces: arthel-rsync-status, pickipedia-rsync-status, backup-pickipedia,
// backup-memory-lane (and the would-be delivery-kid-audit-status).
//
// Each stage independently checks one cron's freshness signal — a log line
// or backup-file mtime — against its own staleness threshold. Stages use
// catchError so one stale cron doesn't mask the rest; the build is FAILURE
// if any stage failed.
pipelineJob('cron-health') {
    description('Host-cron freshness checks (rsync deploys, backups, delivery-kid audit). Runs every 5 minutes; each stage has its own staleness threshold and runs independently.')

    definition {
        cps {
            script('''
                pipeline {
                    agent any

                    options {
                        disableConcurrentBuilds()
                        buildDiscarder(logRotator(numToKeepStr: '50'))
                    }

                    stages {
                        stage('arthel rsync (NFS deploy)') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; WHY=; trap 'echo "\\$? \\$WHY" > "\\$WORKSPACE/.alarm/arthel rsync (NFS deploy)"' EXIT
                                        DEPLOY_LOG="/var/log/nfs-deploy.log"
                                        STALE_MINUTES=10

                                        echo "=== arthel rsync (NFS deploy) ==="
                                        if [ ! -f "\\$DEPLOY_LOG" ]; then
                                            echo "FAIL: log file missing at \\$DEPLOY_LOG"
                                            exit 1
                                        fi

                                        LAST=\\$(grep "Deploy successful" "\\$DEPLOY_LOG" | tail -1)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: no successful deploys recorded yet"
                                            tail -10 "\\$DEPLOY_LOG"
                                            exit 1
                                        fi

                                        LAST_TIME=\\$(echo "\\$LAST" | sed 's/: Deploy successful//')
                                        LAST_EPOCH=\\$(date -d "\\$LAST_TIME" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 60 ))

                                        echo "Last successful: \\$LAST_TIME (\\$AGE min ago)"
                                        # Two failed tries since the last that worked, two minutes apart, can't wait (exit 3:
                                        # report-alarm.sh); one may be the network's.
                                        FAILED=\\$(awk '/: Deploy successful\\$/ {n=0} /: Deploy FAILED\\$/ {n++} END {print n+0}' "\\$DEPLOY_LOG")
                                        if [ "\\$FAILED" -ge 2 ]; then
                                            WHY="\\$FAILED deploys in a row have failed"
                                            echo "FAIL: \\$WHY"
                                            tail -15 "\\$DEPLOY_LOG"
                                            exit 3
                                        fi
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            WHY="no deploy for \\$AGE minutes"
                                            echo "FAIL: stale (>\\$STALE_MINUTES min)"
                                            tail -15 "\\$DEPLOY_LOG"
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        stage('pickipedia rsync (VPS deploy)') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; WHY=; trap 'echo "\\$? \\$WHY" > "\\$WORKSPACE/.alarm/pickipedia rsync (VPS deploy)"' EXIT
                                        DEPLOY_LOG="/var/log/pickipedia-deploy.log"
                                        PAUSE_FILE="/var/jenkins_home/.pickipedia-deploy-paused"
                                        MARKER_FILE="/var/jenkins_home/pickipedia_stage/.deploy-ready"
                                        STALE_MINUTES=10

                                        echo "=== pickipedia rsync (VPS deploy) ==="

                                        # A pause is healthy for a while, not for ever: one left from the
                                        # database-password change (Oct 2026) kept the wiki at 25bce4d for a
                                        # week while every build staged and none shipped.
                                        PAUSE_HOURS=6
                                        if [ -f "\\$PAUSE_FILE" ]; then
                                            PAUSED_H=\\$(( (\\$(date +%s) - \\$(stat -c %Y "\\$PAUSE_FILE")) / 3600 ))
                                            echo "PAUSED \\$PAUSED_H h ago: \\$(cat \\$PAUSE_FILE)"
                                            if [ "\\$PAUSED_H" -ge "\\$PAUSE_HOURS" ]; then
                                                echo "FAIL: paused for \\$PAUSE_HOURS hours or more. Nothing staged reaches the wiki until"
                                                echo "      /var/jenkins_home/.pickipedia-deploy-paused is removed (or touched, to keep holding)"
                                                exit 1
                                            fi
                                            echo "(healthy for now — deploys are intentionally stopped)"
                                            exit 0
                                        fi

                                        if [ ! -f "\\$DEPLOY_LOG" ]; then
                                            echo "FAIL: log file missing at \\$DEPLOY_LOG"
                                            exit 1
                                        fi

                                        LAST=\\$(grep -i "deploy successful" "\\$DEPLOY_LOG" | tail -1)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: no successful deploys recorded yet"
                                            tail -10 "\\$DEPLOY_LOG"
                                            exit 1
                                        fi

                                        LAST_TIME=\\$(echo "\\$LAST" | sed 's/: .*[Dd]eploy successful//')
                                        LAST_EPOCH=\\$(date -d "\\$LAST_TIME" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 60 ))

                                        echo "Last successful: \\$LAST_TIME (\\$AGE min ago)"
                                        # Two failed tries since the last that worked, two minutes apart, can't wait (exit 3:
                                        # report-alarm.sh); one may be the network's.
                                        FAILED=\\$(awk '/: PickiPedia deploy successful\\$/ {n=0} /: PickiPedia deploy FAILED\\$/ {n++} END {print n+0}' "\\$DEPLOY_LOG")
                                        if [ "\\$FAILED" -ge 2 ]; then
                                            WHY="\\$FAILED deploys in a row have failed"
                                            echo "FAIL: \\$WHY"
                                            tail -15 "\\$DEPLOY_LOG"
                                            exit 3
                                        fi
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            WHY="no deploy for \\$AGE minutes"
                                            echo "FAIL: stale (>\\$STALE_MINUTES min)"
                                            echo ""
                                            echo "--- Marker file ---"
                                            if [ -f "\\$MARKER_FILE" ]; then
                                                MARKER_AGE=\\$(( (\\$(date +%s) - \\$(stat -c %Y "\\$MARKER_FILE")) / 60 ))
                                                echo "Marker EXISTS (\\$MARKER_AGE min): \\$(cat \\$MARKER_FILE)"
                                            else
                                                echo "Marker absent — Jenkins build cron may not be writing it"
                                            fi
                                            echo ""
                                            echo "--- Recent errors ---"
                                            grep -iE "error|fail|denied|refused|timeout" "\\$DEPLOY_LOG" | tail -5 || echo "(no errors found)"
                                            echo ""
                                            echo "--- Tail of log ---"
                                            tail -15 "\\$DEPLOY_LOG"
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // smoke.py against the live wiki, run by the wiki deploy (smoke-pickipedia.sh), its tally a SMOKE
                        // line in the deploy log: red when the last run failed or couldn't run, or when no run has
                        // happened for 3 hours while deploys aren't paused (Justin, #ramp, 11 Dec 2026, row 96).
                        stage('pickipedia smoke') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/pickipedia smoke"' EXIT
                                        LOG="/var/log/pickipedia-deploy.log"
                                        PAUSE_FILE="/var/jenkins_home/.pickipedia-deploy-paused"
                                        STALE_HOURS=3

                                        echo "=== pickipedia smoke ==="
                                        LAST=\\$(grep ' SMOKE ' "\\$LOG" 2>/dev/null | tail -1 || true)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: no SMOKE line in \\$LOG: the smoke test has never run after a deploy"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$(echo "\\$LAST" | cut -d' ' -f1)" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 3600 ))
                                        STATE=\\$(echo "\\$LAST" | cut -d' ' -f3)
                                        echo "Last run: \\$LAST (\\$AGE hours ago)"
                                        if [ "\\$STATE" != "OK" ]; then
                                            echo "FAIL: the last smoke run was \\$STATE"
                                            grep -A20 -F "\\$LAST" "\\$LOG" | tail -n +2 | grep '^    ' | head -20
                                            exit 1
                                        fi
                                        if [ "\\$AGE" -ge "\\$STALE_HOURS" ] && [ ! -f "\\$PAUSE_FILE" ]; then
                                            echo "FAIL: no smoke run for \\$AGE hours"
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        stage('pickipedia backup') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/pickipedia backup"' EXIT
                                        BACKUP_LOG="/var/log/pickipedia-backup.log"
                                        BACKUP_DIR="/mnt/persist/pickipedia/backups"
                                        STALE_HOURS=25

                                        echo "=== pickipedia backup ==="
                                        if [ ! -f "\\$BACKUP_LOG" ]; then
                                            echo "WARN: log file missing — backup may not have run yet"
                                            exit 0
                                        fi

                                        LAST=\\$(grep "Backup successful" "\\$BACKUP_LOG" | tail -1)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: no successful backups recorded yet"
                                            tail -10 "\\$BACKUP_LOG"
                                            exit 1
                                        fi

                                        LAST_TIME=\\$(echo "\\$LAST" | cut -c1-19)
                                        LAST_EPOCH=\\$(date -d "\\$LAST_TIME" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 3600 ))

                                        echo "Last successful: \\$LAST_TIME (\\$AGE hours ago)"
                                        if [ "\\$AGE" -gt "\\$STALE_HOURS" ]; then
                                            echo "FAIL: stale (>\\$STALE_HOURS hours)"
                                            tail -15 "\\$BACKUP_LOG"
                                            exit 1
                                        fi

                                        # Sanity: latest .sql.gz should not be tiny
                                        if [ -d "\\$BACKUP_DIR" ]; then
                                            LATEST=\\$(ls -t "\\$BACKUP_DIR"/*.sql.gz 2>/dev/null | head -1)
                                            if [ -n "\\$LATEST" ]; then
                                                SIZE=\\$(stat -c%s "\\$LATEST")
                                                echo "Latest backup file: \\$(basename \\$LATEST) (\\$SIZE bytes)"
                                                if [ "\\$SIZE" -lt 1000 ]; then
                                                    echo "FAIL: backup file suspiciously small"
                                                    exit 1
                                                fi
                                            fi
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // maybelle's two disks, as check-maybelle-disk.sh reads them on the host (maybelle.yml); it decides
                        // RED and OK. The root disk: Jenkins, Docker's images and containers.
                        stage('maybelle disk') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; WHY=; trap 'echo "\\$? \\$WHY" > "\\$WORKSPACE/.alarm/maybelle disk"' EXIT
                                        LOG="/var/log/maybelle-disk.log"
                                        DISK="/"
                                        STALE_MINUTES=20

                                        echo "=== maybelle disk ==="
                                        LAST=\\$(grep -F " disk=\\$DISK " "\\$LOG" 2>/dev/null | tail -1 || true)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: nothing about \\$DISK in \\$LOG: check-maybelle-disk.sh has never run"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$(echo "\\$LAST" | cut -d' ' -f1)" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 60 ))
                                        echo "Last check: \\$LAST (\\$AGE min ago)"
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            echo "FAIL: check-maybelle-disk.sh hasn't run for \\$AGE min"
                                            exit 1
                                        fi
                                        case "\\$LAST" in
                                            *" OK disk="*) echo "OK" ;;
                                            *)
                                                WHAT=\\$(grep ' WHAT ' "\\$LOG" | tail -1 | cut -d' ' -f1)
                                                [ -z "\\$WHAT" ] || [ "\\$DISK" != / ] || grep -F "\\$WHAT WHAT " "\\$LOG" | cut -d' ' -f3-
                                                echo "FAIL: \\$LAST"
                                                PCT=\\$(for w in \\$LAST; do case "\\$w" in pct=*) echo "\\${w#pct=}" ;; esac; done)
                                                AVAIL=\\$(for w in \\$LAST; do case "\\$w" in avail=*) echo "\\${w#avail=}" ;; esac; done)
                                                [ -z "\\$PCT" ] || WHY="\\${PCT}% full, \\$AVAIL free"
                                                # Nearly full can't wait (exit 3: report-alarm.sh).
                                                [ "\\${PCT:-0}" -lt 96 ] || exit 3
                                                exit 1 ;;
                                        esac
                                    """
                                }
                            }
                        }

                        // The volume: the backups, postgres, githouse and glitchtip. 2 Nov 2026 it reached 100% with no
                        // warning and took memory search down.
                        stage('maybelle volume') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; WHY=; trap 'echo "\\$? \\$WHY" > "\\$WORKSPACE/.alarm/maybelle volume"' EXIT
                                        LOG="/var/log/maybelle-disk.log"
                                        DISK="/mnt/persist"
                                        STALE_MINUTES=20

                                        echo "=== maybelle volume ==="
                                        LAST=\\$(grep -F " disk=\\$DISK " "\\$LOG" 2>/dev/null | tail -1 || true)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: nothing about \\$DISK in \\$LOG: check-maybelle-disk.sh has never run"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$(echo "\\$LAST" | cut -d' ' -f1)" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 60 ))
                                        echo "Last check: \\$LAST (\\$AGE min ago)"
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            echo "FAIL: check-maybelle-disk.sh hasn't run for \\$AGE min"
                                            exit 1
                                        fi
                                        case "\\$LAST" in
                                            *" OK disk="*) echo "OK" ;;
                                            *)
                                                WHAT=\\$(grep ' WHAT ' "\\$LOG" | tail -1 | cut -d' ' -f1)
                                                [ -z "\\$WHAT" ] || [ "\\$DISK" != / ] || grep -F "\\$WHAT WHAT " "\\$LOG" | cut -d' ' -f3-
                                                echo "FAIL: \\$LAST"
                                                PCT=\\$(for w in \\$LAST; do case "\\$w" in pct=*) echo "\\${w#pct=}" ;; esac; done)
                                                AVAIL=\\$(for w in \\$LAST; do case "\\$w" in avail=*) echo "\\${w#avail=}" ;; esac; done)
                                                [ -z "\\$PCT" ] || WHY="\\${PCT}% full, \\$AVAIL free"
                                                # Nearly full can't wait (exit 3: report-alarm.sh).
                                                [ "\\${PCT:-0}" -lt 96 ] || exit 3
                                                exit 1 ;;
                                        esac
                                    """
                                }
                            }
                        }

                        // hunter's root filesystem, by what is free: a magenta rebuild needs about 11GB for a while
                        // (17 Nov: one hit ENOSPC mid-deploy), so red under 15. It was red from 85%, about 22GB free, which
                        // every ordinary rebuild crossed (Justin, #ops, 26 Dec 2026). Under 5 can't wait (exit 3).
                        stage('hunter disk') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; WHY=; trap 'echo "\\$? \\$WHY" > "\\$WORKSPACE/.alarm/hunter disk"' EXIT
                                        LOG="/var/log/hunter-disk.log"
                                        STALE_MINUTES=15
                                        RED_GB=15
                                        URGENT_GB=5

                                        echo "=== hunter disk ==="
                                        LAST=\\$(tail -1 "\\$LOG" 2>/dev/null || true)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: nothing in \\$LOG: check-hunter-disk.sh has never run"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$(echo "\\$LAST" | cut -d' ' -f1)" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 60 ))
                                        echo "Last check: \\$LAST (\\$AGE min ago)"
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            echo "FAIL: check-hunter-disk.sh hasn't run for \\$AGE min"
                                            exit 1
                                        fi
                                        case "\\$LAST" in
                                            *" UNREACHABLE "*)
                                                echo "FAIL: hunter unreachable from maybelle"
                                                exit 1 ;;
                                        esac
                                        AVAIL=\\$(for w in \\$LAST; do case "\\$w" in avail=*) echo "\\${w#avail=}" ;; esac; done)
                                        # df -h's own words: 20G, 9.5G, 512M, 0, 1.2T. In whole GB, rounded down.
                                        N=\\${AVAIL%[KMGTB]}; N=\\${N%%.*}
                                        case "\\$N" in
                                            ''|*[!0-9]*)
                                                echo "FAIL: malformed hunter disk line: \\$LAST"
                                                exit 1 ;;
                                        esac
                                        case "\\$AVAIL" in
                                            *G) FREE=\\$N ;;
                                            *T) FREE=\\$((N * 1024)) ;;
                                            *) FREE=0 ;;
                                        esac
                                        if [ "\\$FREE" -lt "\\$RED_GB" ]; then
                                            WHY="\\$AVAIL free on hunter"
                                            echo "FAIL: \\$WHY (red under \\${RED_GB}G; a rebuild needs about 11)"
                                            [ "\\$FREE" -ge "\\$URGENT_GB" ] || exit 3
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // The emergency way into hunter, tried once a day (check-recovery.sh): nothing else opens it, so
                        // a dead token or a broken install would be found on the day it's needed.
                        stage('recovery opens') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; WHY=; trap 'echo "\\$? \\$WHY" > "\\$WORKSPACE/.alarm/recovery opens"' EXIT
                                        LOG="/var/log/recovery-check.log"
                                        STALE_HOURS=26

                                        echo "=== recovery opens ==="
                                        LAST=\\$(tail -1 "\\$LOG" 2>/dev/null || true)
                                        if [ -z "\\$LAST" ]; then
                                            WHY="check-recovery.sh has never run"
                                            echo "FAIL: \\$WHY"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$(echo "\\$LAST" | cut -d' ' -f1)" +%s 2>/dev/null || echo 0)
                                        AGE_H=\\$(( (\\$(date +%s) - LAST_EPOCH) / 3600 ))
                                        echo "Last check: \\$LAST (\\$AGE_H h ago)"
                                        if [ "\\$AGE_H" -ge "\\$STALE_HOURS" ]; then
                                            WHY="not tried for \\$AGE_H hours"
                                            echo "FAIL: \\$WHY"
                                            exit 1
                                        fi
                                        case "\\$LAST" in
                                            *" OK "*)
                                                echo "OK" ;;
                                            *)
                                                WHY=\\$(echo "\\$LAST" | cut -d' ' -f3-)
                                                echo "FAIL: \\$WHY (on hunter: journalctl -t recovery-check)"
                                                exit 1 ;;
                                        esac
                                    """
                                }
                            }
                        }

                        stage('memory-lane backup') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/memory-lane backup"' EXIT
                                        BACKUP_DIR="/mnt/persist/magenta/backups"
                                        STALE_HOURS=3

                                        echo "=== memory-lane backup ==="
                                        if [ ! -d "\\$BACKUP_DIR" ]; then
                                            echo "FAIL: backup directory missing at \\$BACKUP_DIR"
                                            exit 1
                                        fi

                                        LATEST=\\$(ls -t "\\$BACKUP_DIR"/*.dump 2>/dev/null | head -1)
                                        if [ -z "\\$LATEST" ]; then
                                            echo "FAIL: no .dump files found"
                                            exit 1
                                        fi

                                        AGE=\\$(( (\\$(date +%s) - \\$(stat -c%Y "\\$LATEST")) / 3600 ))
                                        SIZE=\\$(numfmt --to=iec \\$(stat -c%s "\\$LATEST"))
                                        echo "Latest dump: \\$(basename \\$LATEST) — \\$SIZE — \\$AGE hours old"

                                        if [ "\\$AGE" -gt "\\$STALE_HOURS" ]; then
                                            echo "FAIL: stale (>\\$STALE_HOURS hours)"
                                            ls -lht "\\$BACKUP_DIR"/*.dump 2>/dev/null | head -5
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // The day's copy (the 03:00 dump, kept 7 days) and its offsite mirror.
                        // Unwatched after backup-memory-lane was folded in here, daily/ sat empty
                        // from December 2025 and the offsite copy with it (found 18 Oct 2026).
                        stage('memory-lane daily backup') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/memory-lane daily backup"' EXIT
                                        DAILY_DIR="/mnt/persist/magenta/backups/daily"
                                        STALE_HOURS=26

                                        echo "=== memory-lane daily backup ==="
                                        LATEST=\\$(ls -t "\\$DAILY_DIR"/*.dump 2>/dev/null | head -1)
                                        if [ -z "\\$LATEST" ]; then
                                            echo "FAIL: no daily backup in \\$DAILY_DIR (the 03:00 dump is kept there)"
                                            exit 1
                                        fi
                                        AGE=\\$(( (\\$(date +%s) - \\$(stat -c%Y "\\$LATEST")) / 3600 ))
                                        COUNT=\\$(ls "\\$DAILY_DIR"/*.dump | wc -l)
                                        echo "Newest daily: \\$(basename \\$LATEST), \\$AGE hours old, \\$COUNT kept"
                                        if [ "\\$AGE" -gt "\\$STALE_HOURS" ]; then
                                            echo "FAIL: stale (>\\$STALE_HOURS hours)"
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        stage('memory-lane offsite backup') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/memory-lane offsite backup"' EXIT
                                        LOG="/var/log/nfs-backup.log"
                                        STALE_HOURS=26

                                        echo "=== memory-lane offsite backup ==="
                                        LAST=\\$(grep "Offsite backup sync successful" "\\$LOG" 2>/dev/null | tail -1)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: no successful offsite sync in \\$LOG"
                                            exit 1
                                        fi
                                        WHEN=\\$(echo "\\$LAST" | sed 's/: Offsite backup sync successful//')
                                        AGE=\\$(( (\\$(date +%s) - \\$(date -d "\\$WHEN" +%s 2>/dev/null || echo 0)) / 3600 ))
                                        SIZE=\\$(grep "total size is" "\\$LOG" | tail -1 | awk '{print \\$4}' | tr -d ',')
                                        echo "Last offsite sync: \\$WHEN (\\$AGE hours ago), \\$SIZE bytes"
                                        if [ "\\$AGE" -gt "\\$STALE_HOURS" ]; then
                                            echo "FAIL: stale (>\\$STALE_HOURS hours)"
                                            exit 1
                                        fi
                                        if [ -z "\\$SIZE" ] || [ "\\$SIZE" = "0" ]; then
                                            echo "FAIL: the offsite copy is empty: daily/ had nothing to send"
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // The vault password belongs on maybelle only while a deploy runs. The host cron
                        // vault-password-sweep.sh (maybelle.yml) removes it if it finds it otherwise, and logs
                        // REMOVED; this stays red for a day after, so it's said in #ops and wakes someone.
                        // Red too if the sweep stops running.
                        stage('vault password sweep') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/vault password sweep"' EXIT
                                        LOG="/var/log/vault-password-sweep.log"
                                        STALE_MINUTES=25

                                        echo "=== vault password sweep ==="
                                        LAST=\\$(tail -1 "\\$LOG" 2>/dev/null || true)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: nothing in \\$LOG: the sweep has never run"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$(echo "\\$LAST" | cut -d' ' -f1)" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 60 ))
                                        echo "Last sweep: \\$LAST (\\$AGE min ago)"
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            echo "FAIL: the sweep hasn't run for \\$AGE min"
                                            exit 1
                                        fi

                                        # ISO times sort as text. The sweep trims this log itself and keeps about two weeks.
                                        SINCE=\\$(date -u -d '24 hours ago' +%Y-%m-%dT%H:%M:%SZ)
                                        FOUND=\\$(awk -v since="\\$SINCE" '\\$2 ~ /^REMOVE/ && \\$1 >= since' "\\$LOG")
                                        if [ -n "\\$FOUND" ]; then
                                            echo "FAIL: the vault password was on maybelle's volume outside a deploy, and the sweep removed it:"
                                            echo "\\$FOUND"
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // The offsite backup (offsite-backup.sh, 05:00 UTC): everything a cold start needs, in one
                        // restic repository off maybelle. Each run ends with a RESULT line: OK, DEGRADED (sent,
                        // but a part was stale or missing) or FAILED. Red on anything but OK, or no run in 26 hours.
                        stage('offsite backup') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/offsite backup"' EXIT
                                        LOG="/var/log/offsite-backup.log"
                                        STALE_HOURS=26

                                        echo "=== offsite backup ==="
                                        LAST=\\$(grep ' RESULT ' "\\$LOG" 2>/dev/null | tail -1 || true)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: no result in \\$LOG: the offsite backup has never run"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$(echo "\\$LAST" | cut -d' ' -f1)" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 3600 ))
                                        STATE=\\$(echo "\\$LAST" | cut -d' ' -f3)
                                        echo "Last run: \\$LAST (\\$AGE hours ago)"
                                        if [ "\\$AGE" -gt "\\$STALE_HOURS" ]; then
                                            echo "FAIL: no run for \\$AGE hours"
                                            exit 1
                                        fi
                                        RESTORED=\\$(grep ' restore test OK' "\\$LOG" 2>/dev/null | tail -1 || true)
                                        echo "Last restore test: \\${RESTORED:-none yet}"
                                        if [ "\\$STATE" != "OK" ] && [ "\\$STATE" != "PENDING" ]; then
                                            echo "FAIL: the last run was \\$STATE"
                                            grep ' problem: ' "\\$LOG" | tail -8
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // githouse on maybelle (16 Nov: wedged for 35+ min on "Cannot fork" / "Connection reset"
                        // after PID 1 failed to reap orphans; the banner still printed before KEX failed). Both
                        // its loop (branches.json rewritten every ~10s) and sshd past KEX ("Permission denied")
                        // must answer.
                        stage('githouse') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/githouse"' EXIT
                                        BRANCHES="/srv/git/branches.json"
                                        LOG="/srv/git/githouse.log"
                                        GITHOUSE_HOST="10.0.0.2"
                                        GITHOUSE_PORT="2222"
                                        STALE_MINUTES=5

                                        echo "=== githouse ==="
                                        if [ ! -f "\\$BRANCHES" ]; then
                                            echo "FAIL: \\$BRANCHES missing"
                                            exit 1
                                        fi
                                        AGE=\\$(( (\\$(date +%s) - \\$(stat -c%Y "\\$BRANCHES")) / 60 ))
                                        echo "branches.json age: \\$AGE min"
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            echo "FAIL: githouse loop stale (>\\$STALE_MINUTES min)"
                                            tail -15 "\\$LOG" 2>/dev/null || true
                                            exit 1
                                        fi

                                        SSH_OUT=\\$(ssh -T -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10 -p "\\$GITHOUSE_PORT" "git@\\$GITHOUSE_HOST" 2>&1 || true)
                                        case "\\$SSH_OUT" in
                                            *"Permission denied"*)
                                                echo "sshd KEX + auth reachable"
                                                echo "OK" ;;
                                            *)
                                                echo "FAIL: sshd on \\$GITHOUSE_HOST:\\$GITHOUSE_PORT did not reach auth:"
                                                echo "\\$SSH_OUT"
                                                tail -15 "\\$LOG" 2>/dev/null || true
                                                exit 1 ;;
                                        esac
                                    """
                                }
                            }
                        }

                        stage('delivery-kid audit') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/delivery-kid audit"' EXIT
                                        AUDIT_LOG="/var/log/delivery-kid-audit.log"
                                        STALE_MINUTES=70

                                        echo "=== delivery-kid audit ==="
                                        if [ ! -f "\\$AUDIT_LOG" ]; then
                                            echo "WARN: log file missing — audit cron may not have run yet"
                                            exit 0
                                        fi

                                        LAST=\\$(grep "audit end" "\\$AUDIT_LOG" | tail -1)
                                        if [ -z "\\$LAST" ]; then
                                            echo "FAIL: no completed audit runs recorded yet"
                                            tail -20 "\\$AUDIT_LOG"
                                            exit 1
                                        fi

                                        # Format: "=== 2026-04-25T04:00:01Z audit end (rc=0) ==="
                                        LAST_TIME=\\$(echo "\\$LAST" | sed -E 's/=== ([^ ]+) audit end.*/\\\\1/')
                                        LAST_EPOCH=\\$(date -d "\\$LAST_TIME" +%s 2>/dev/null || echo 0)
                                        AGE=\\$(( (\\$(date +%s) - LAST_EPOCH) / 60 ))

                                        echo "Last audit end: \\$LAST_TIME (\\$AGE min ago)"
                                        if [ "\\$AGE" -gt "\\$STALE_MINUTES" ]; then
                                            echo "FAIL: stale (>\\$STALE_MINUTES min)"
                                            tail -20 "\\$AUDIT_LOG"
                                            exit 1
                                        fi
                                        echo "OK"
                                    """
                                }
                            }
                        }

                        // Runs on the pickipedia VPS rather than here, so the
                        // signal comes over HTTP instead of off a local log.
                        // A held run — the change budget refusing an unusually
                        // large edit — is deliberately not a failure here; it
                        // wants a person to look, and it will keep saying so
                        // until one does.
                        stage('pickipedia podcast import') {
                            steps {
                                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                                    sh """
                                        mkdir -p "\\$WORKSPACE/.alarm"; trap 'echo \\$? > "\\$WORKSPACE/.alarm/pickipedia podcast import"' EXIT
                                        STATUS_URL="https://pickipedia.xyz/status/podcast-import.txt"
                                        STALE_HOURS=30

                                        echo "=== pickipedia podcast import ==="
                                        BODY=\\$(curl -fsS --max-time 30 "\\$STATUS_URL" 2>&1) || {
                                            echo "WARN: no status yet at \\$STATUS_URL"
                                            echo "      (expected until the import has run once)"
                                            exit 0
                                        }
                                        echo "\\$BODY"

                                        LAST_TIME=\\$(echo "\\$BODY" | sed -n 's/^run: //p' | tail -1)
                                        if [ -z "\\$LAST_TIME" ]; then
                                            echo "FAIL: status file has no run timestamp"
                                            exit 1
                                        fi
                                        LAST_EPOCH=\\$(date -d "\\$LAST_TIME" +%s 2>/dev/null || echo 0)
                                        AGE_H=\\$(( (\\$(date +%s) - LAST_EPOCH) / 3600 ))
                                        echo "Last run: \\$LAST_TIME (\\$AGE_H h ago)"

                                        if [ "\\$AGE_H" -gt "\\$STALE_HOURS" ]; then
                                            echo "FAIL: stale (>\\$STALE_HOURS h) — the daily import has not run"
                                            exit 1
                                        fi

                                        case "\\$BODY" in
                                            *"result: OK"*)
                                                echo "OK" ;;
                                            *"result: HELD"*)
                                                echo "FAIL: held for review — more pages would change than the"
                                                echo "      budget allows. This is the guard working. Look at the"
                                                echo "      breakdown above, and if it is intended, run the import"
                                                echo "      by hand with a raised --max-changes."
                                                exit 1 ;;
                                            *)
                                                echo "FAIL: import did not report success"
                                                exit 1 ;;
                                        esac
                                    """
                                }
                            }
                        }
                    }

                    post {
                        always {
                            // A stage that turned red, or green again, is told to magenta (report-alarm.sh).
                            sh 'bash /var/jenkins_home/bin/report-alarm.sh cron-health "$WORKSPACE/.alarm"; rm -rf "$WORKSPACE/.alarm"'
                            script {
                                if (currentBuild.result == 'FAILURE') {
                                    echo "One or more cron checks STALE — see failed stages above."
                                } else {
                                    echo "All cron checks healthy."
                                }
                            }
                        }
                    }
                }
            '''.stripIndent())
            sandbox()
        }
    }

    triggers {
        cron('*/5 * * * *')
    }
}
