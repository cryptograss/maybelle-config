pipelineJob('pickipedia-uptime') {
    description('HTTP health check for PickiPedia production (pickipedia.xyz) - runs every minute. Alerts after 2 consecutive failures.')
    logRotator {
        // Every-minute cron with no rotator accumulated 22GB of build records
        // over months. 100 keeps ~1.7hr of context for post-incident debugging;
        // daysToKeep(3) is the hard ceiling.
        numToKeep(100)
        daysToKeep(3)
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
                        timeout(time: 10, unit: 'MINUTES')
                    }

                    environment {
                        FAILURE_COUNT_FILE = '/var/jenkins_home/pickipedia-uptime-failures.txt'
                        ALERT_THRESHOLD = '2'
                    }

                    stages {
                        stage('Check HTTP status') {
                            steps {
                                script {
                                    def httpCode = sh(script: """
                                        curl -s -o /dev/null -w "%{http_code}" --max-time 30 "https://pickipedia.xyz/wiki/Main_Page"
                                    """, returnStdout: true).trim()

                                    echo "HTTP Status: ${httpCode}"

                                    if (httpCode == '200') {
                                        echo "OK: PickiPedia is UP"
                                    } else {
                                        env.WHY = "pickipedia.xyz answers HTTP ${httpCode}"  // 000: no answer at all
                                        error("FAIL: PickiPedia returned HTTP ${httpCode}")
                                    }
                                }
                            }
                        }

                        stage('Check API endpoint') {
                            steps {
                                script {
                                    def apiCode = sh(script: """
                                        curl -s -o /dev/null -w "%{http_code}" --max-time 30 "https://pickipedia.xyz/api.php?action=query&meta=siteinfo&format=json"
                                    """, returnStdout: true).trim()

                                    echo "API Status: ${apiCode}"

                                    if (apiCode == '200') {
                                        echo "OK: MediaWiki API responding"
                                    } else {
                                        echo "WARNING: API returned HTTP ${apiCode}"
                                    }
                                }
                            }
                        }
                    }

                    post {
                        failure {
                            script {
                                echo "=== PICKIPEDIA IS DOWN ==="

                                // Read current failure count
                                def failureCount = 1
                                if (fileExists(env.FAILURE_COUNT_FILE)) {
                                    def countStr = readFile(env.FAILURE_COUNT_FILE).trim()
                                    failureCount = countStr.isInteger() ? countStr.toInteger() + 1 : 1
                                }

                                // Write updated count
                                writeFile file: env.FAILURE_COUNT_FILE, text: failureCount.toString()
                                echo "Consecutive failures: ${failureCount}"

                                // From the second in a row, an alarm that can't wait (3: report-alarm.sh, which says it once).
                                if (failureCount >= env.ALERT_THRESHOLD.toInteger()) {
                                    writeFile file: '.alarm/PickiPedia', text: "3 ${env.WHY ?: 'the check itself failed'}"
                                }
                            }
                        }
                        success {
                            script {
                                echo "PickiPedia health check passed"
                                writeFile file: '.alarm/PickiPedia', text: '0'

                                // Check if we were previously down and should send recovery alert
                                if (fileExists(env.FAILURE_COUNT_FILE)) {
                                    def countStr = readFile(env.FAILURE_COUNT_FILE).trim()
                                    def prevFailures = countStr.isInteger() ? countStr.toInteger() : 0

                                    if (prevFailures >= env.ALERT_THRESHOLD.toInteger()) {
                                        echo "=== RECOVERY ==="
                                        echo "PickiPedia is back UP after ${prevFailures} failures"
                                    }

                                    // Reset failure count
                                    sh 'rm -f /var/jenkins_home/pickipedia-uptime-failures.txt'
                                }
                            }
                        }
                        // Last, once failure or success has run: what they wrote in .alarm goes to magenta.
                        cleanup {
                            sh 'mkdir -p "$WORKSPACE/.alarm"; bash /var/jenkins_home/bin/report-alarm.sh pickipedia-uptime "$WORKSPACE/.alarm"; rm -rf "$WORKSPACE/.alarm"'
                        }
                    }
                }
            '''.stripIndent())
            sandbox()
        }
    }
    triggers {
        cron('* * * * *')  // Run every minute
    }
}
