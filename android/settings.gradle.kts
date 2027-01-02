pluginManagement {
    repositories {
        google()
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

rootProject.name = "AirwaveLog"
include(":app")
include(":dsp-native")
include(":ai-pipeline")
include(":data")
include(":sync")
include(":car-auto")
