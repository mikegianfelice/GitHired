/**
 * AUTO-GENERATED from jobseek/data/skill_vocabulary.json
 * Do not edit by hand — run: python3 tools/generate_skill_vocab_site.py
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  root.GitHiredSkillVocab = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";
  return {
  "version": 1,
  "skills": [
    {
      "canonical": "Python",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bpython\\b",
          "flags": "i"
        },
        {
          "regex": "\\bpyspark\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "TypeScript",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\btypescript\\b",
          "flags": "i"
        },
        {
          "regex": "(?<![A-Za-z0-9_])TS(?![A-Za-z0-9_])",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "JavaScript",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bjavascript\\b",
          "flags": "i"
        },
        {
          "regex": "(?<![A-Za-z0-9_])JS(?![A-Za-z0-9_])",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Go",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgolang\\b",
          "flags": "i"
        },
        {
          "regex": "\\bgo\\s*lang\\b",
          "flags": "i"
        },
        {
          "regex": "\\bgo(?:lang)?\\s+(?:engineer|developer|programmer|backend|programming)\\b",
          "flags": "i"
        },
        {
          "regex": "\\bGo\\s+programming\\s+language\\b",
          "flags": "i"
        },
        {
          "regex": "\\bGo\\b(?!-)",
          "flags": ""
        },
        {
          "regex": "(?:languages?|stack|experience|proficien\\w*|skills?)[:\\s].{0,80}\\bGo\\b(?!-)",
          "flags": "i"
        },
        {
          "regex": "\\bGo\\b(?!-)\\s*(?:[,/]|or|and)\\s*(?:python|java|rust|ruby|typescript|kotlin|scala|c\\+\\+|c#|javascript)",
          "flags": "i"
        },
        {
          "regex": "(?:python|java|rust|ruby|typescript|kotlin|scala|c\\+\\+|c#|javascript)\\s*(?:[,/]|or|and)\\s*\\bGo\\b(?!-)",
          "flags": "i"
        },
        {
          "regex": "(?:python|java|rust|ruby|typescript|kotlin|scala)\\s+or\\s+Go\\b(?!-)",
          "flags": "i"
        },
        {
          "regex": "\\bGo\\s+or\\s+(?:python|java|rust|ruby|typescript|kotlin|scala)\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Rust",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\brust\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Java",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bjava\\b(?!script)",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Kotlin",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bkotlin\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "C++",
      "category": "technology",
      "patterns": [
        {
          "regex": "(?<![A-Za-z0-9_])c\\+\\+(?:\\d+)?(?![A-Za-z0-9_+#])",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "C#",
      "category": "technology",
      "patterns": [
        {
          "regex": "(?<![A-Za-z0-9_])c#(?![A-Za-z0-9_#])",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": ".NET",
      "category": "technology",
      "patterns": [
        {
          "regex": "(?<![A-Za-z0-9])\\.NET(?:\\s*(?:Core|Framework|5|\\d+(?:\\.\\d+)*))?(?![A-Za-z0-9])",
          "flags": "i"
        },
        {
          "regex": "\\basp\\.?\\s*NET\\b",
          "flags": "i"
        },
        {
          "regex": "\\bdotnet\\b",
          "flags": "i"
        },
        {
          "regex": "\\b\\.NET\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Ruby",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bruby\\b",
          "flags": "i"
        },
        {
          "regex": "\\brails\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Scala",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bscala\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Swift",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bSwift\\b",
          "flags": ""
        },
        {
          "regex": "(?:ios|iphone|ipad|apple|xcode|swiftui|uikit|objective[\\s\\-]?c).{0,48}\\bswift\\b",
          "flags": "i"
        },
        {
          "regex": "\\bswift\\b.{0,48}(?:ios|iphone|ipad|apple|xcode|swiftui|uikit|objective[\\s\\-]?c)",
          "flags": "i"
        },
        {
          "regex": "(?:languages?|stack|experience|proficien\\w*|skills?)[:\\s].{0,80}\\bSwift\\b",
          "flags": "i"
        },
        {
          "regex": "(?:python|kotlin|java|go|typescript|javascript|rust|ruby|scala|c\\+\\+|c#)\\s*(?:[,/]|or|and)\\s*\\bSwift\\b",
          "flags": "i"
        },
        {
          "regex": "\\bSwift\\b\\s*(?:[,/]|or|and)\\s*(?:python|kotlin|java|go|typescript|javascript|rust|ruby|scala)",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "SQL",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bsql\\b",
          "flags": "i"
        },
        {
          "regex": "\\bpl\\/?sql\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "SQL Server",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bmicrosoft\\s+sql\\s*server\\b",
          "flags": "i"
        },
        {
          "regex": "\\bsql\\s*server\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmssql\\b",
          "flags": "i"
        },
        {
          "regex": "\\bms[\\s\\-]?sql\\b",
          "flags": "i"
        },
        {
          "regex": "\\bt-?sql\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "PostgreSQL",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bpostgres(?:ql)?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "MySQL",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bmysql\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Oracle",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\boracle\\s+(?:db|database|sql)\\b",
          "flags": "i"
        },
        {
          "regex": "\\boracle\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "MongoDB",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bmongo(?:db)?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Redis",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bredis(?:\\s+cache)?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Elasticsearch",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\belasticsearch\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "OpenSearch",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bopensearch\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "ClickHouse",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bclickhouse\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "BigQuery",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bbigquery\\b",
          "flags": "i"
        },
        {
          "regex": "\\bbig\\s*query\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "NoSQL",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bnosql\\b",
          "flags": "i"
        },
        {
          "regex": "\\bno[\\s\\-]?sql\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "DynamoDB",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bdynamodb\\b",
          "flags": "i"
        },
        {
          "regex": "\\bamazon\\s+dynamodb\\b",
          "flags": "i"
        },
        {
          "regex": "\\baws\\s+dynamodb\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "PySpark",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bpyspark\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Spark",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bapache\\s+spark\\b",
          "flags": "i"
        },
        {
          "regex": "\\bpyspark\\b",
          "flags": "i"
        },
        {
          "regex": "\\bSpark\\b",
          "flags": ""
        },
        {
          "regex": "(?:hadoop|databricks|data\\s+pipeline|streaming|etl|scala|big\\s+data|dataframe|spark\\s+sql).{0,48}\\bspark\\b",
          "flags": "i"
        },
        {
          "regex": "\\bspark\\b.{0,48}(?:hadoop|databricks|dataframe|streaming|etl|cluster|pipeline|sql|job)",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Kafka",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bkafka\\b",
          "flags": "i"
        },
        {
          "regex": "\\bapache\\s+kafka\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Airflow",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bairflow\\b",
          "flags": "i"
        },
        {
          "regex": "\\bapache\\s+airflow\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "dbt",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bdbt\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Databricks",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bdatabricks\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Snowflake",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bsnowflake\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Delta Lake",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bdelta\\s*lake\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Unity Catalog",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bunity\\s+catalog\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Hadoop",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bhadoop\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Control-M",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bcontrol[\\s\\-]?m\\b",
          "flags": "i"
        },
        {
          "regex": "\\bcontrolm\\b",
          "flags": "i"
        },
        {
          "regex": "\\bbmc\\s+control[\\s\\-]?m\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "SSIS",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bssis\\b",
          "flags": "i"
        },
        {
          "regex": "\\bsql\\s+server\\s+integration\\s+services\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Informatica",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\binformatica\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Power BI",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bpower\\s*bi\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Tableau",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\btableau\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Data pipelines",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bdata\\s+pipelines?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bpipeline\\s+orchestration\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "ETL",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\betl\\b",
          "flags": "i"
        },
        {
          "regex": "\\belt\\b",
          "flags": "i"
        },
        {
          "regex": "\\betl\\s*/\\s*elt\\b",
          "flags": "i"
        },
        {
          "regex": "\\belt\\s*/\\s*etl\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Data modeling",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bdata\\s+model(?:ling|ing)\\b",
          "flags": "i"
        },
        {
          "regex": "\\bdimensional\\s+model(?:ling|ing)\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Data quality",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bdata\\s+quality\\b",
          "flags": "i"
        },
        {
          "regex": "\\bdata\\s+observability\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Docker",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bdocker\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Kubernetes",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bkubernetes\\b",
          "flags": "i"
        },
        {
          "regex": "\\bk8s\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Helm",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bhelm\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Ansible",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bansible\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Terraform",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bterraform\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "AWS",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\baws\\b",
          "flags": "i"
        },
        {
          "regex": "\\bamazon web services\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "GCP",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgcp\\b",
          "flags": "i"
        },
        {
          "regex": "\\bgoogle cloud(?:\\s+platform)?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Azure",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bazure\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "AWS Lambda",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\baws\\s+lambda\\b",
          "flags": "i"
        },
        {
          "regex": "\\bamazon\\s+lambda\\b",
          "flags": "i"
        },
        {
          "regex": "\\blambda\\s+functions?\\b",
          "flags": "i"
        },
        {
          "regex": "(?:aws|amazon|serverless).{0,40}\\blambda\\b",
          "flags": "i"
        },
        {
          "regex": "\\blambda\\b.{0,40}(?:aws|amazon|serverless)",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "S3",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bamazon\\s+s3\\b",
          "flags": "i"
        },
        {
          "regex": "\\baws\\s+s3\\b",
          "flags": "i"
        },
        {
          "regex": "\\bs3\\s+buckets?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bs3\\s+objects?\\b",
          "flags": "i"
        },
        {
          "regex": "(?:aws|amazon|cloud\\s+storage).{0,40}\\bs3\\b",
          "flags": "i"
        },
        {
          "regex": "\\bs3\\b.{0,40}(?:aws|amazon|bucket|object\\s+storage)",
          "flags": "i"
        },
        {
          "regex": "(?<![A-Za-z0-9])S3(?![A-Za-z0-9])",
          "flags": ""
        }
      ]
    },
    {
      "canonical": "EKS",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bamazon\\s+eks\\b",
          "flags": "i"
        },
        {
          "regex": "\\baws\\s+eks\\b",
          "flags": "i"
        },
        {
          "regex": "\\beks\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "ECS",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bamazon\\s+ecs\\b",
          "flags": "i"
        },
        {
          "regex": "\\baws\\s+ecs\\b",
          "flags": "i"
        },
        {
          "regex": "(?:aws|amazon|fargate).{0,40}\\becs\\b",
          "flags": "i"
        },
        {
          "regex": "\\becs\\b.{0,40}(?:aws|amazon|fargate|container)",
          "flags": "i"
        },
        {
          "regex": "(?<![A-Za-z0-9])ECS(?![A-Za-z0-9])",
          "flags": ""
        }
      ]
    },
    {
      "canonical": "Azure Data Factory",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bazure\\s+data\\s+factory\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Azure DevOps",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bazure\\s+devops\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "GitHub Actions",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgithub\\s+actions\\b",
          "flags": "i"
        },
        {
          "regex": "\\bgh\\s+actions\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Jenkins",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bjenkins\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "CI/CD",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bci\\s*/\\s*cd\\b",
          "flags": "i"
        },
        {
          "regex": "\\bci-cd\\b",
          "flags": "i"
        },
        {
          "regex": "\\bci\\s+cd\\b",
          "flags": "i"
        },
        {
          "regex": "\\bcontinuous\\s+integration\\b",
          "flags": "i"
        },
        {
          "regex": "\\bcontinuous\\s+delivery\\b",
          "flags": "i"
        },
        {
          "regex": "\\bcontinuous\\s+deployment\\b",
          "flags": "i"
        },
        {
          "regex": "\\bcontinuous\\s+integration(?:\\s*/\\s*|\\s+and\\s+|\\s+)(?:continuous\\s+)?(?:delivery|deployment)\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Linux",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\blinux\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Bash",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bbash\\b",
          "flags": "i"
        },
        {
          "regex": "\\bshell\\s+scripting\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Prometheus",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bprometheus\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Grafana",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgrafana\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Datadog",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bdatadog\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "OpenTelemetry",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bopentelemetry\\b",
          "flags": "i"
        },
        {
          "regex": "\\bopen\\s+telemetry\\b",
          "flags": "i"
        },
        {
          "regex": "\\botel\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Infrastructure as Code",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\binfrastructure\\s+as\\s+code\\b",
          "flags": "i"
        },
        {
          "regex": "\\biac\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Argo CD",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bargo\\s*cd\\b",
          "flags": "i"
        },
        {
          "regex": "\\bargocd\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "GitLab",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgitlab\\b",
          "flags": "i"
        },
        {
          "regex": "\\bgitlab\\s+ci\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "IAM",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\biam\\b",
          "flags": "i"
        },
        {
          "regex": "\\bidentity\\s+and\\s+access\\s+management\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "React",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\breact(?:\\.?js)?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Next.js",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bnext\\.?js\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Node",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bnode\\.?js\\b",
          "flags": "i"
        },
        {
          "regex": "\\bNode\\b",
          "flags": ""
        }
      ]
    },
    {
      "canonical": "Vue.js",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bvue\\.?js\\b",
          "flags": "i"
        },
        {
          "regex": "\\bVue\\b",
          "flags": ""
        },
        {
          "regex": "(?:frameworks?|frontend|front[\\s\\-]?end|stack|skills?)[:\\s].{0,80}\\bvue\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Angular",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bangular(?:\\.?js)?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "GraphQL",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgraphql\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "gRPC",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgrpc\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "REST APIs",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\brest(?:ful)?\\s+apis?\\b",
          "flags": "i"
        },
        {
          "regex": "\\brest(?:ful)?\\s+services?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bRESTful\\b",
          "flags": ""
        },
        {
          "regex": "\\bREST\\s+API",
          "flags": ""
        }
      ]
    },
    {
      "canonical": "PyTorch",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bpytorch\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "TensorFlow",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\btensorflow\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "scikit-learn",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bscikit[\\-\\s]?learn\\b",
          "flags": "i"
        },
        {
          "regex": "\\bsklearn\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "MLflow",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bmlflow\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Machine Learning",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bmachine\\s+learning\\b",
          "flags": "i"
        },
        {
          "regex": "(?<![A-Za-z0-9_])ML(?![A-Za-z0-9_])",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Deep Learning",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bdeep\\s+learning\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "LLM",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bllms?\\b",
          "flags": "i"
        },
        {
          "regex": "\\blarge language models?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "LangChain",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\blangchain\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "LangGraph",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\blanggraph\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "RAG",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bretrieval[\\-\\s]augmented(?:\\s+generation)?\\b",
          "flags": "i"
        },
        {
          "regex": "\\brag\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "pgvector",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bpgvector\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Hugging Face",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bhugging\\s*face\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "MCP",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bmodel\\s+context\\s+protocol\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmcp\\s+servers?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmcp\\s+clients?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmcp\\s+tools?\\b",
          "flags": "i"
        },
        {
          "regex": "(?:ai\\s+agents?|agentic|llm|llms|claude|cursor|anthropic|openai|tool(?:ing)?\\s+call|copilot|langchain|langgraph).{0,80}\\bmcp\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmcp\\b.{0,80}(?:ai\\s+agents?|agentic|llm|llms|tool(?:ing)?|claude|cursor|anthropic|openai|server|client|model\\s+context)",
          "flags": "i"
        },
        {
          "regex": "(?:languages?|stack|experience|skills?|tools?)[:\\s].{0,100}\\bMCP\\b(?!\\s+protocol\\b)",
          "flags": ""
        }
      ]
    },
    {
      "canonical": "AI Agents",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bai\\s+agents?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bagentic\\b",
          "flags": "i"
        },
        {
          "regex": "\\bagentic\\s+(?:ai|workflows?|systems?|architectures?)\\b",
          "flags": "i"
        },
        {
          "regex": "\\bautonomous\\s+agents?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Generative AI",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bgenerative\\s+ai\\b",
          "flags": "i"
        },
        {
          "regex": "\\bgen\\s*ai\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Embeddings",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bembeddings?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bvector\\s+embeddings?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Vector databases",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bvector\\s+(?:data)?bases?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bvector\\s+stores?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bpinecone\\b",
          "flags": "i"
        },
        {
          "regex": "\\bweaviate\\b",
          "flags": "i"
        },
        {
          "regex": "\\bchroma(?:db)?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bqdrant\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmilvus\\b",
          "flags": "i"
        },
        {
          "regex": "\\bfaiss\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "LLM evaluation",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bllm\\s+eval(?:uation)?s?\\b",
          "flags": "i"
        },
        {
          "regex": "\\beval(?:uation)?s?\\s+(?:of\\s+|for\\s+)?llms?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmodel\\s+eval(?:uation)?s?\\b",
          "flags": "i"
        },
        {
          "regex": "\\braise[ls]\\b",
          "flags": "i"
        },
        {
          "regex": "\\bdeepeval\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "MLOps",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bmlops\\b",
          "flags": "i"
        },
        {
          "regex": "\\bml\\s+ops\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Security",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bappsec\\b",
          "flags": "i"
        },
        {
          "regex": "\\bdevsecops\\b",
          "flags": "i"
        },
        {
          "regex": "\\bsecurity engineer(?:ing)?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bapplication security\\b",
          "flags": "i"
        },
        {
          "regex": "\\binformation security\\b",
          "flags": "i"
        },
        {
          "regex": "\\bcybersecurity\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "OAuth",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\boauth\\s*2(?:\\.0)?\\b",
          "flags": "i"
        },
        {
          "regex": "\\boauth\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Android",
      "category": "technology",
      "patterns": [
        {
          "regex": "\\bandroid\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Observability",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bobservability\\b",
          "flags": "i"
        },
        {
          "regex": "\\bobservability\\s+stack\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Distributed systems",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bdistributed\\s+systems?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Microservices",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bmicroservices?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bmicro[\\s\\-]?services?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "SRE",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bsite\\s+reliability\\b",
          "flags": "i"
        },
        {
          "regex": "\\bsre\\b",
          "flags": "i"
        },
        {
          "regex": "\\bslos?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bslis?\\b",
          "flags": "i"
        },
        {
          "regex": "\\berror\\s+budgets?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Event-driven architecture",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bevent[\\s\\-]driven\\b",
          "flags": "i"
        },
        {
          "regex": "\\bevent[\\s\\-]driven\\s+architectures?\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "System design",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bsystem\\s+design\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Agile",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bagile\\b",
          "flags": "i"
        },
        {
          "regex": "\\bscrum\\b",
          "flags": "i"
        },
        {
          "regex": "\\bkanban\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Git",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bgit\\b(?!hub|lab|ops|ile)",
          "flags": "i"
        },
        {
          "regex": "\\bversion\\s+control\\b",
          "flags": "i"
        }
      ]
    },
    {
      "canonical": "Automated testing",
      "category": "practice",
      "patterns": [
        {
          "regex": "\\bautomated\\s+testing\\b",
          "flags": "i"
        },
        {
          "regex": "\\btest\\s+automation\\b",
          "flags": "i"
        },
        {
          "regex": "\\bunit\\s+tests?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bintegration\\s+tests?\\b",
          "flags": "i"
        },
        {
          "regex": "\\be2e\\s+tests?\\b",
          "flags": "i"
        },
        {
          "regex": "\\bend[\\s\\-]to[\\s\\-]end\\s+tests?\\b",
          "flags": "i"
        }
      ]
    }
  ],
  "aliases": {
    ".net": ".NET",
    ".net core": ".NET",
    "agentic": "AI Agents",
    "agentic ai": "AI Agents",
    "agenticai": "AI Agents",
    "agile": "Agile",
    "ai agent": "AI Agents",
    "ai agents": "AI Agents",
    "aiagent": "AI Agents",
    "aiagents": "AI Agents",
    "airflow": "Airflow",
    "amazon ecs": "ECS",
    "amazon s3": "S3",
    "amazon web services": "AWS",
    "amazonecs": "ECS",
    "amazons3": "S3",
    "amazonwebservices": "AWS",
    "android": "Android",
    "angular": "Angular",
    "ansible": "Ansible",
    "apache airflow": "Airflow",
    "apache kafka": "Kafka",
    "apache spark": "Spark",
    "apacheairflow": "Airflow",
    "apachekafka": "Kafka",
    "apachespark": "Spark",
    "application security": "Security",
    "applicationsecurity": "Security",
    "appsec": "Security",
    "argo cd": "Argo CD",
    "argo-cd": "Argo CD",
    "argocd": "Argo CD",
    "asp.net": ".NET",
    "asp.net core": ".NET",
    "aspnet": ".NET",
    "aspnetcore": ".NET",
    "automated testing": "Automated testing",
    "automatedtesting": "Automated testing",
    "aws": "AWS",
    "aws ecs": "ECS",
    "aws lambda": "AWS Lambda",
    "aws s3": "S3",
    "awsecs": "ECS",
    "awslambda": "AWS Lambda",
    "awss3": "S3",
    "azure": "Azure",
    "azure data factory": "Azure Data Factory",
    "azure devops": "Azure DevOps",
    "azuredatafactory": "Azure Data Factory",
    "azuredevops": "Azure DevOps",
    "bash": "Bash",
    "big query": "BigQuery",
    "bigquery": "BigQuery",
    "c plus plus": "C++",
    "c sharp": "C#",
    "c#": "C#",
    "c++": "C++",
    "chromadb": "Vector databases",
    "ci cd": "CI/CD",
    "ci-cd": "CI/CD",
    "ci/cd": "CI/CD",
    "cicd": "CI/CD",
    "clickhouse": "ClickHouse",
    "continuous delivery": "CI/CD",
    "continuous deployment": "CI/CD",
    "continuous integration": "CI/CD",
    "continuousdelivery": "CI/CD",
    "continuousdeployment": "CI/CD",
    "continuousintegration": "CI/CD",
    "control m": "Control-M",
    "control-m": "Control-M",
    "controlm": "Control-M",
    "cplusplus": "C++",
    "cpp": "C++",
    "csharp": "C#",
    "cybersecurity": "Security",
    "data modeling": "Data modeling",
    "data modelling": "Data modeling",
    "data pipeline": "Data pipelines",
    "data pipelines": "Data pipelines",
    "data quality": "Data quality",
    "databricks": "Databricks",
    "datadog": "Datadog",
    "datamodeling": "Data modeling",
    "datamodelling": "Data modeling",
    "datapipeline": "Data pipelines",
    "datapipelines": "Data pipelines",
    "dataquality": "Data quality",
    "dbt": "dbt",
    "deep learning": "Deep Learning",
    "deeplearning": "Deep Learning",
    "delta lake": "Delta Lake",
    "deltalake": "Delta Lake",
    "devsecops": "Security",
    "distributed system": "Distributed systems",
    "distributed systems": "Distributed systems",
    "distributedsystem": "Distributed systems",
    "distributedsystems": "Distributed systems",
    "docker": "Docker",
    "dot net": ".NET",
    "dotnet": ".NET",
    "dynamodb": "DynamoDB",
    "ecs": "ECS",
    "eks": "EKS",
    "elasticsearch": "Elasticsearch",
    "elt": "ETL",
    "elt etl": "ETL",
    "elt/etl": "ETL",
    "eltetl": "ETL",
    "embedding": "Embeddings",
    "embeddings": "Embeddings",
    "etl": "ETL",
    "etl elt": "ETL",
    "etl/elt": "ETL",
    "etlelt": "ETL",
    "event driven": "Event-driven architecture",
    "event driven architecture": "Event-driven architecture",
    "event-driven": "Event-driven architecture",
    "event-driven architecture": "Event-driven architecture",
    "eventdriven": "Event-driven architecture",
    "eventdrivenarchitecture": "Event-driven architecture",
    "faiss": "Vector databases",
    "gcp": "GCP",
    "gen ai": "Generative AI",
    "genai": "Generative AI",
    "generative ai": "Generative AI",
    "generativeai": "Generative AI",
    "gh actions": "GitHub Actions",
    "ghactions": "GitHub Actions",
    "git": "Git",
    "github actions": "GitHub Actions",
    "githubactions": "GitHub Actions",
    "gitlab": "GitLab",
    "go": "Go",
    "go lang": "Go",
    "golang": "Go",
    "google cloud": "GCP",
    "google cloud platform": "GCP",
    "googlecloud": "GCP",
    "googlecloudplatform": "GCP",
    "grafana": "Grafana",
    "graphql": "GraphQL",
    "grpc": "gRPC",
    "hadoop": "Hadoop",
    "helm": "Helm",
    "hugging face": "Hugging Face",
    "huggingface": "Hugging Face",
    "iac": "Infrastructure as Code",
    "iam": "IAM",
    "identity and access management": "IAM",
    "identityandaccessmanagement": "IAM",
    "informatica": "Informatica",
    "infrastructure as code": "Infrastructure as Code",
    "infrastructureascode": "Infrastructure as Code",
    "integration testing": "Automated testing",
    "integrationtesting": "Automated testing",
    "java": "Java",
    "javascript": "JavaScript",
    "jenkins": "Jenkins",
    "js": "JavaScript",
    "k8s": "Kubernetes",
    "kafka": "Kafka",
    "kanban": "Agile",
    "kotlin": "Kotlin",
    "kubernetes": "Kubernetes",
    "lambda": "AWS Lambda",
    "langchain": "LangChain",
    "langgraph": "LangGraph",
    "large language model": "LLM",
    "large language models": "LLM",
    "largelanguagemodel": "LLM",
    "largelanguagemodels": "LLM",
    "linux": "Linux",
    "llm": "LLM",
    "llm eval": "LLM evaluation",
    "llm evaluation": "LLM evaluation",
    "llmeval": "LLM evaluation",
    "llmevaluation": "LLM evaluation",
    "llms": "LLM",
    "machine learning": "Machine Learning",
    "machinelearning": "Machine Learning",
    "mcp": "MCP",
    "mcp client": "MCP",
    "mcp server": "MCP",
    "mcpclient": "MCP",
    "mcpserver": "MCP",
    "micro services": "Microservices",
    "micro-services": "Microservices",
    "microservice": "Microservices",
    "microservices": "Microservices",
    "microsoft sql server": "SQL Server",
    "microsoftsqlserver": "SQL Server",
    "milvus": "Vector databases",
    "ml": "Machine Learning",
    "ml ops": "MLOps",
    "mlflow": "MLflow",
    "mlops": "MLOps",
    "model context protocol": "MCP",
    "model evaluation": "LLM evaluation",
    "modelcontextprotocol": "MCP",
    "modelevaluation": "LLM evaluation",
    "mongo": "MongoDB",
    "mongodb": "MongoDB",
    "ms sql": "SQL Server",
    "mssql": "SQL Server",
    "mysql": "MySQL",
    "net": ".NET",
    "netcore": ".NET",
    "next.js": "Next.js",
    "nextjs": "Next.js",
    "no sql": "NoSQL",
    "no-sql": "NoSQL",
    "node": "Node",
    "node.js": "Node",
    "nodejs": "Node",
    "nosql": "NoSQL",
    "oauth": "OAuth",
    "oauth 2": "OAuth",
    "oauth 2.0": "OAuth",
    "oauth2": "OAuth",
    "oauth20": "OAuth",
    "observability": "Observability",
    "open telemetry": "OpenTelemetry",
    "opensearch": "OpenSearch",
    "opentelemetry": "OpenTelemetry",
    "oracle": "Oracle",
    "otel": "OpenTelemetry",
    "pgvector": "pgvector",
    "pinecone": "Vector databases",
    "pl sql": "SQL",
    "pl/sql": "SQL",
    "plsql": "SQL",
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "power bi": "Power BI",
    "powerbi": "Power BI",
    "prometheus": "Prometheus",
    "psql": "PostgreSQL",
    "py": "Python",
    "pyspark": "PySpark",
    "python": "Python",
    "pytorch": "PyTorch",
    "qdrant": "Vector databases",
    "rag": "RAG",
    "rails": "Ruby",
    "react": "React",
    "redis": "Redis",
    "redis cache": "Redis",
    "rediscache": "Redis",
    "rest": "REST APIs",
    "rest api": "REST APIs",
    "rest apis": "REST APIs",
    "restapi": "REST APIs",
    "restapis": "REST APIs",
    "restful": "REST APIs",
    "restful api": "REST APIs",
    "restfulapi": "REST APIs",
    "ruby": "Ruby",
    "ruby on rails": "Ruby",
    "rubyonrails": "Ruby",
    "rust": "Rust",
    "s3": "S3",
    "s3 bucket": "S3",
    "s3bucket": "S3",
    "scala": "Scala",
    "scikit learn": "scikit-learn",
    "scikit-learn": "scikit-learn",
    "scikitlearn": "scikit-learn",
    "scrum": "Agile",
    "security": "Security",
    "site reliability": "SRE",
    "site reliability engineering": "SRE",
    "sitereliability": "SRE",
    "sitereliabilityengineering": "SRE",
    "sklearn": "scikit-learn",
    "sli": "SRE",
    "slo": "SRE",
    "slos": "SRE",
    "snowflake": "Snowflake",
    "spark": "Spark",
    "sql": "SQL",
    "sql server": "SQL Server",
    "sqlserver": "SQL Server",
    "sre": "SRE",
    "ssis": "SSIS",
    "swift": "Swift",
    "system design": "System design",
    "systemdesign": "System design",
    "t sql": "SQL Server",
    "t-sql": "SQL Server",
    "tableau": "Tableau",
    "tensorflow": "TensorFlow",
    "terraform": "Terraform",
    "test automation": "Automated testing",
    "testautomation": "Automated testing",
    "ts": "TypeScript",
    "tsql": "SQL Server",
    "typescript": "TypeScript",
    "unit testing": "Automated testing",
    "unittesting": "Automated testing",
    "unity catalog": "Unity Catalog",
    "unitycatalog": "Unity Catalog",
    "vector database": "Vector databases",
    "vector databases": "Vector databases",
    "vector db": "Vector databases",
    "vector store": "Vector databases",
    "vectordatabase": "Vector databases",
    "vectordatabases": "Vector databases",
    "vectordb": "Vector databases",
    "vectorstore": "Vector databases",
    "version control": "Git",
    "versioncontrol": "Git",
    "vue": "Vue.js",
    "vue.js": "Vue.js",
    "vuejs": "Vue.js",
    "weaviate": "Vector databases"
  },
  "categories": {
    ".NET": "technology",
    "AI Agents": "technology",
    "AWS": "technology",
    "AWS Lambda": "technology",
    "Agile": "practice",
    "Airflow": "technology",
    "Android": "technology",
    "Angular": "technology",
    "Ansible": "technology",
    "Argo CD": "technology",
    "Automated testing": "practice",
    "Azure": "technology",
    "Azure Data Factory": "technology",
    "Azure DevOps": "technology",
    "Bash": "technology",
    "BigQuery": "technology",
    "C#": "technology",
    "C++": "technology",
    "CI/CD": "technology",
    "ClickHouse": "technology",
    "Control-M": "technology",
    "Data modeling": "practice",
    "Data pipelines": "practice",
    "Data quality": "practice",
    "Databricks": "technology",
    "Datadog": "technology",
    "Deep Learning": "technology",
    "Delta Lake": "technology",
    "Distributed systems": "practice",
    "Docker": "technology",
    "DynamoDB": "technology",
    "ECS": "technology",
    "EKS": "technology",
    "ETL": "technology",
    "Elasticsearch": "technology",
    "Embeddings": "technology",
    "Event-driven architecture": "practice",
    "GCP": "technology",
    "Generative AI": "technology",
    "Git": "practice",
    "GitHub Actions": "technology",
    "GitLab": "technology",
    "Go": "technology",
    "Grafana": "technology",
    "GraphQL": "technology",
    "Hadoop": "technology",
    "Helm": "technology",
    "Hugging Face": "technology",
    "IAM": "technology",
    "Informatica": "technology",
    "Infrastructure as Code": "practice",
    "Java": "technology",
    "JavaScript": "technology",
    "Jenkins": "technology",
    "Kafka": "technology",
    "Kotlin": "technology",
    "Kubernetes": "technology",
    "LLM": "technology",
    "LLM evaluation": "practice",
    "LangChain": "technology",
    "LangGraph": "technology",
    "Linux": "technology",
    "MCP": "technology",
    "MLOps": "technology",
    "MLflow": "technology",
    "Machine Learning": "technology",
    "Microservices": "practice",
    "MongoDB": "technology",
    "MySQL": "technology",
    "Next.js": "technology",
    "NoSQL": "technology",
    "Node": "technology",
    "OAuth": "technology",
    "Observability": "practice",
    "OpenSearch": "technology",
    "OpenTelemetry": "technology",
    "Oracle": "technology",
    "PostgreSQL": "technology",
    "Power BI": "technology",
    "Prometheus": "technology",
    "PySpark": "technology",
    "PyTorch": "technology",
    "Python": "technology",
    "RAG": "technology",
    "REST APIs": "practice",
    "React": "technology",
    "Redis": "technology",
    "Ruby": "technology",
    "Rust": "technology",
    "S3": "technology",
    "SQL": "technology",
    "SQL Server": "technology",
    "SRE": "practice",
    "SSIS": "technology",
    "Scala": "technology",
    "Security": "technology",
    "Snowflake": "technology",
    "Spark": "technology",
    "Swift": "technology",
    "System design": "practice",
    "Tableau": "technology",
    "TensorFlow": "technology",
    "Terraform": "technology",
    "TypeScript": "technology",
    "Unity Catalog": "technology",
    "Vector databases": "technology",
    "Vue.js": "technology",
    "dbt": "technology",
    "gRPC": "technology",
    "pgvector": "technology",
    "scikit-learn": "technology"
  },
  "related": {
    "PostgreSQL": [
      "SQL"
    ],
    "MySQL": [
      "SQL"
    ],
    "SQL Server": [
      "SQL"
    ],
    "PySpark": [
      "Python",
      "Spark"
    ],
    "Node": [
      "JavaScript"
    ],
    "JavaScript": [
      "Node"
    ]
  },
  "jobExpand": {
    "PySpark": [
      "Python",
      "Spark"
    ],
    "SQL Server": [
      "SQL"
    ],
    "Node": [
      "Node"
    ]
  }
};
});
