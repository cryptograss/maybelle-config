pipelineJob('connectome-archive') {
    description('The archiver (pickipedia tools/bandcamp_archive.py): a record in Category:Archival on delivery-kid requested is harvested from its Bandcamp page and delivered to delivery-kid, as ConnectomeWalk-bot. No timer: started by a person with Build Now, until it has earned one. Its pipeline is pickipedia\'s tools/archive.Jenkinsfile, so it changes by a merge there.')
    properties {
        disableConcurrentBuilds()
    }
    logRotator {
        numToKeep(30)
    }
    definition {
        cpsScm {
            scm {
                git {
                    remote {
                        // githouse's copy, as pickipedia-build's: production there moves only by a signed merge.
                        url('file:///srv/git/pickipedia.git')
                    }
                    branch('*/production')
                }
            }
            scriptPath('tools/archive.Jenkinsfile')
        }
    }
}
