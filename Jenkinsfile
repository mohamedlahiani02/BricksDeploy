pipeline {
    agent {
        kubernetes {
            yaml '''
                apiVersion: v1
                kind: Pod
                spec:
                  containers:
                  - name: deployer
                    image: cognirainternships.azurecr.io/deployer:v1
                    command: [sleep]
                    args: [infinity]
                    securityContext:
                      runAsUser: 0
                  - name: kaniko
                    image: gcr.io/kaniko-project/executor:debug
                    command: [sleep]
                    args: [infinity]
                    volumeMounts:
                    - name: jenkins-docker-cfg
                      mountPath: /kaniko/.docker
                  volumes:
                  - name: jenkins-docker-cfg
                    projected:
                      sources:
                      - secret:
                          name: regcreds-internship
                          items:
                            - key: .dockerconfigjson
                              path: config.json
            '''
        }
    }

    environment {
        IMAGE_NAME = "cognirainternships.azurecr.io/deployer"
        IMAGE_TAG  = "${GIT_COMMIT.take(7)}"
    }

    stages {

        stage("Unit Tests") {
            steps {
                container('deployer') {
                    sh "PYTHONPATH=\$(pwd) /app/.venv/bin/pytest tests/unit/ -v"
                }
            }
        }

        // Integration Tests disabled — runs on-demand only, not on every build.
        // stage("Integration Tests") {
        //     steps {
        //         withCredentials([
        //             string(credentialsId: "DATABRICKS_HOST", variable: "DATABRICKS_HOST"),
        //             string(credentialsId: "DATABRICKS_CLIENT_ID", variable: "DATABRICKS_CLIENT_ID"),
        //             string(credentialsId: "DATABRICKS_CLIENT_SECRET", variable: "DATABRICKS_CLIENT_SECRET"),
        //             string(credentialsId: "AZURE_TENANT_ID", variable: "AZURE_TENANT_ID"),
        //         ]) {
        //             container('deployer') {
        //                 sh """
        //                     PYTHONPATH=\$(pwd) /app/.venv/bin/pytest tests/integration/ -v -s \
        //                         --host \$DATABRICKS_HOST \
        //                         --client-id \$DATABRICKS_CLIENT_ID \
        //                         --client-secret \$DATABRICKS_CLIENT_SECRET \
        //                         --tenant-id \$AZURE_TENANT_ID
        //                 """
        //             }
        //         }
        //     }
        // }

        stage("Build") {
            when { not { branch 'main' } }
            steps {
                container('kaniko') {
                    sh "/kaniko/executor --context `pwd` --dockerfile Dockerfile --no-push"
                }
            }
        }

        stage("Build & Push") {
            when { branch 'main' }
            steps {
                container('kaniko') {
                    sh "/kaniko/executor --context `pwd` --dockerfile Dockerfile --destination ${IMAGE_NAME}:${IMAGE_TAG}"
                }
            }
        }

    }
}
