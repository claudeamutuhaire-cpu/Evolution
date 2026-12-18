plugins {
        id("com.android.application")
            id("org.jetbrains.kotlin.android")
}

android {
        namespace = "ai.hunt.companion"
            compileSdk = 35

                defaultConfig {
                            applicationId = "ai.hunt.companion"
                                    minSdk = 29
                                            targetSdk = 35
                                                    versionCode = 1
                                                            versionName = "1.0"

                                                                    ndk {
                                                                                    abiFilters += "armeabi-v7a"
                                                                    }
                }

                    buildTypes {
                                getByName("release") {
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