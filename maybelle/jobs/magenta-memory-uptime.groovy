pipelineJob('magenta-memory-uptime') {
    description('''Health check for the magenta memory stack — MCP query server, Memory Lane read API, and watcher ingest.

Runs every 15 minutes, alerts after 2 consecutive failures.

Exists because the MCP server went down and stayed down through four consecutive magent wakeups without anyone noticing. Its failure is silent: magent bootstraps degraded and carries on, so nothing surfaces unless someone reads the wakeup message carefully.''')
    logRotator {
        numToKeep(100)
        daysToKeep(7)
    }
    definition {
        cps {
            script('''
                pipeline {
                    agent any

                    options {
                        disableConcurrentBuilds()
                        // A run caught by a Jenkins restart used to come back and hang, holding up every later one
                        // (26 Dec 2026: no check ran for over ten minutes after a redeploy). It ends instead; and
                        // no run, hung or waiting, goes on past this.
                        disableResume()
                        timeout(time: 15, unit: 'MINUTES')
                    }

                    environment {
                        FAILURE_COUNT_FILE = '/var/jenkins_home/magenta-memory-uptime-failures.txt'
                        ALERT_THRESHOLD = '2'
                    }

                    stages {
                        stage('Run health checks') {
                            steps {
                                script {
                                    // `|| true` so a failing check still yields parseable
                                    // JSON. Letting the non-zero exit throw here would
                                    // lose the per-check detail exactly when it matters.
                                    def result = sh(
                                        script: '/var/jenkins_home/scripts/test-magenta-memory.py --json || true',
                                        returnStdout: true
                                    ).trim()

                                    // ...but `|| true` also swallows the script failing to
                                    // run at all, and readJSON's complaint about empty text
                                    // says nothing about why. Name that case before parsing.
                                    if (!result) {
                                        error("FAIL: health check produced no output — the script did not run. " +
                                              "Expected it at /var/jenkins_home/scripts/test-magenta-memory.py; " +
                                              "ansible copies it there from maybelle/scripts/.")
                                    }

                                    def json = readJSON text: result
                                    echo "Checks passed: ${json.passed}/${json.total}"

                                    json.checks.each { check ->
                                        def status = check.passed ? '✓' : '✗'
                                        def time = check.response_time_ms ? " (${check.response_time_ms.toInteger()}ms)" : ''
                                        echo "${status} ${check.name}: ${check.message}${time}"
                                    }

                                    if (!json.all_passed) {
                                        def failed = json.checks.findAll { !it.passed }.collect { it.name }
                                        env.WHY = failed.join(', ')
                                        error("FAIL: Checks failed: ${failed.join(', ')}")
                                    }

                                    echo "All health checks passed"
                                }
                            }
                        }
                    }

                    post {
                        failure {
                            script {
                                echo "=== MAGENTA MEMORY IS DEGRADED ==="
                                echo "Recovery: ssh maybelle, then 'docker logs mcp-server --tail 100'."
                                echo "A crash loop and a stopped container both look like connection refused."

                                def failureCount = 1
                                if (fileExists(env.FAILURE_COUNT_FILE)) {
                                    def countStr = readFile(env.FAILURE_COUNT_FILE).trim()
                                    failureCount = countStr.isInteger() ? countStr.toInteger() + 1 : 1
                                }

                                writeFile file: env.FAILURE_COUNT_FILE, text: failureCount.toString()
                                echo "Consecutive failures: ${failureCount}"

                                // From the second in a row, an alarm (report-alarm.sh, which says it once).
                                if (failureCount >= env.ALERT_THRESHOLD.toInteger()) {
                                    writeFile file: '.alarm/magenta memory', text: "1 ${env.WHY ?: 'the check itself failed'}"
                                }
                            }
                        }
                        success {
                            script {
                                echo "magenta memory health check passed"
                                writeFile file: '.alarm/magenta memory', text: '0'

                                if (fileExists(env.FAILURE_COUNT_FILE)) {
                                    def countStr = readFile(env.FAILURE_COUNT_FILE).trim()
                                    def prevFailures = countStr.isInteger() ? countStr.toInteger() : 0

                                    if (prevFailures >= env.ALERT_THRESHOLD.toInteger()) {
                                        echo "=== RECOVERY ==="
                                        echo "magenta memory is back UP after ${prevFailures} failures"
                                    }

                                    sh 'rm -f /var/jenkins_home/magenta-memory-uptime-failures.txt'
                                }
                            }
                        }
                        // Last, once failure or success has run: what they wrote in .alarm goes to magenta.
                        cleanup {
                            sh 'mkdir -p "$WORKSPACE/.alarm"; bash /var/jenkins_home/bin/report-alarm.sh magenta-memory-uptime "$WORKSPACE/.alarm"; rm -rf "$WORKSPACE/.alarm"'
                        }
                    }
                }
            '''.stripIndent())
            sandbox()
        }
    }
    triggers {
        // Every 15 minutes. The failure this catches lasted days, so a tighter
        // poll buys nothing and just adds noise.
        cron('*/15 * * * *')
    }
}
