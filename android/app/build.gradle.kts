plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "app.sona.player"
    compileSdk = 34

    defaultConfig {
        applicationId = "app.sona.player"
        minSdk = 24
        targetSdk = 34
        versionCode = 14
        versionName = "1.7.1"
        val sonaUrl = (project.findProperty("SONA_SERVER_URL") as String?) ?: ""
        resValue("string", "default_server_url", sonaUrl)
        ndk {
            abiFilters += listOf("armeabi-v7a", "arm64-v8a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
}
