# GKod

Type a part in plain words and get a 3D model you can print.

**Try it: [shriyamgera.github.io/gkod](https://shriyamgera.github.io/gkod/)**

![The GKod home page: the same wall shelf request answered before and after training](docs/home.png)

## How it works

1. You type something like "a wall shelf, 110 mm wide, with two screw holes".
2. A small AI model writes the part as code.
3. You see it in 3D and change the sizes with sliders.
4. GKod checks that it can be printed.
5. You download the file for your 3D printer.

It all runs in your browser, so what you type stays on your computer. Making your first part downloads the model once (about 1.9 GB), so use a computer with a recent Chrome, Edge or Safari. The examples open without it.

## The fine-tuned model

It started as [Qwen2.5-Coder-1.5B](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct), a small open model that writes code. It was then trained on about 5,600 example parts, all made and checked by a program in this repo.

Results on 400 test requests made by the same program:

| | Before training | After training |
|---|---|---|
| Ready to print | 31.8% | **86.8%** |
| Exactly the right part | 13.0% | **27.3%** |

It is made for simple parts like shelves, hooks, knobs and trays. On 200 real parts from Thingiverse, 64% of its answers were ready to print (17% before), but none was exactly the part asked for.

The model is on [Hugging Face](https://huggingface.co/shriyamgera/gkod-1.5b-browser-int8).

## Run it on your computer

You need Node 22.18 or later.

```sh
npm ci
npm run fetch:openscad
npm run fetch:kiri
npm run dev
```

## Read more

- [Everything in detail](docs/details.md): all features, test results and limits
- [How the model was trained](ml/README.md)
- [How the training parts are made](datagen/README.md)
- [The backend](api/README.md)

Built with [OpenSCAD](https://openscad.org), [three.js](https://threejs.org) and [Kiri:Moto](https://github.com/GridSpace/grid-apps). Licence: [GPL-3.0-or-later](LICENSE). Third-party software is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
