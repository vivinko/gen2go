const path = require('path')
const DotenvWebpack = require('dotenv-webpack')
//const MiniCssExtractPlguin = require('mini-css-extract-plugin')
//const CopyWebpackPlugin = require('copy-webpack-plugin')

module.exports = (env, argv) => {
    return {
        mode: 'development',
        entry: './src/app.ts',
        output: {
            path: path.resolve(__dirname, 'dist'),
            filename: 'js/gen2go.js',
            library: 'gen2go',
            libraryTarget: 'umd'
        },
        module: {
            rules: [
                {
                    test: /\.tsx?$/,
                    use: [
                        {
                            loader: 'babel-loader',
                            options: {
                                presets: [
                                    '@babel/preset-env',
                                    '@babel/preset-typescript'
                                ]
                            }
                        },
                        'ts-loader'
                    ],
                    exclude: /node_modules/    
                },
                {
                    test: /\.js$/,
                    use: {
                        loader: 'babel-loader',
                        options: {
                            presets: ['@babel/preset-env']
                        }
                    },
                    exclude: /node_modules/
                },
                /*
                {
                    test: /\.scss$/,
                    use: [
                        argv.mode !== 'production' ? 'style-loader' : MiniCssExtractPlguin.loader,
                        'css-loader',
                        'sass-loader',
                    ],
                },
                */
            ],
        },
        resolve: {
            extensions: ['.tsx', '.ts', '.js'],
            alias: {
                Plugins: path.resolve(__dirname, 'src/plugins/')
            }
        },
        plugins: [
            // systemvars: Dockerビルド時などに、.envファイルではなく環境変数でENDPOINT等を渡せるようにする。
            // silent: .envファイルがなくても警告を出さない（ENDPOINT未指定ならスクリプトの配信元を使う）。
            new DotenvWebpack({ systemvars: true, silent: true }),
            /*
            new MiniCssExtractPlguin({
                filename: 'css/gen2go.css',
            }),
            */
            /*
            new CopyWebpackPlugin({
                patterns: [
                    //{ from: 'public/index.html', to: 'index.html' },
                    //{ from: 'public/images', to: 'images' },
                    //{ from: 'public/css', to: 'css' },
                ],
            }),
            */
        ],
        devServer: {
            static: {
                directory: path.join(__dirname, 'public')
            },
            compress: true,
            port: 3000,
            open: false
        }    
    }
}