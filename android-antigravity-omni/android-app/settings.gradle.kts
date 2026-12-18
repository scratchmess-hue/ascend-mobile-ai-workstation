pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "AndroidAntigravityOmni"

include(
    ":app",
    ":core:designsystem",
    ":core:model",
    ":core:database",
    ":core:security",
    ":core:brain",
    ":core:devicecontrol",
    ":core:runtime",
    ":core:agent",
    ":feature:orbit",
    ":feature:artifacts",
    ":feature:preview",
    ":feature:platform"
)
