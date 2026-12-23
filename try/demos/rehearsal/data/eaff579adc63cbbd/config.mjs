export * from "../../../../assets/848362c-906d55ba9a768075/runtime.mjs";
export {startDemo} from "../../../../assets/848362c-906d55ba9a768075/demo.mjs";
export const runtime = new URL("../../../../assets/848362c-906d55ba9a768075/", import.meta.url);
export default {url: import.meta.url, ...{
  "title": "CNTRL: FANTOM-07 rehearsal",
  "inputLabel": "Simulated FANTOM-07",
  "layout": {
    "width": 1200.0,
    "height": 640.0,
    "faceplate": "mc6-pro.svg"
  },
  "arguments": [
    "/demo/session",
    "/demo/setup.bin",
    "1",
    "8",
    "/demo/fonts/CourierPrime.cfont",
    "16",
    "/demo/fonts/AtkinsonNextSemiBold.cfont",
    "17",
    "/demo/fonts/Arimo.cfont",
    "19",
    "/demo/fonts/TamzenBold7x13.cfont",
    "2",
    "/demo/fonts/ComicRelief.cfont",
    "3",
    "/demo/fonts/Circuit.cfont",
    "4",
    "/demo/fonts/CircuitBold.cfont",
    "5",
    "/demo/fonts/StillTime.cfont",
    "6",
    "/demo/fonts/MetalLord.cfont",
    "7",
    "/demo/fonts/CaveatBold.cfont",
    "9",
    "/demo/fonts/CourierPrimeBold.cfont",
    "10",
    "/demo/fonts/DecoRound.cfont",
    "11",
    "/demo/fonts/DMSerifDisplay.cfont",
    "12",
    "/demo/fonts/CollegeBlock.cfont",
    "13",
    "/demo/fonts/OrnamentalSlab.cfont",
    "14",
    "/demo/fonts/RubikDistressed.cfont",
    "15",
    "/demo/fonts/SpecialElite.cfont",
    "18",
    "/demo/fonts/ArimoBold.cfont",
    "20",
    "/demo/fonts/BarlowCondensedSemiBold.cfont",
    "21",
    "/demo/fonts/BungeeShade.cfont"
  ],
  "displays": [
    {
      "label": "LCD 1",
      "width": 160,
      "height": 128,
      "placement": {
        "x": 118.0,
        "y": 224.0,
        "width": 230.0,
        "height": 184.0
      }
    },
    {
      "label": "LCD 2",
      "width": 160,
      "height": 128,
      "placement": {
        "x": 486.0,
        "y": 224.0,
        "width": 230.0,
        "height": 184.0
      }
    },
    {
      "label": "LCD 3",
      "width": 160,
      "height": 128,
      "placement": {
        "x": 854.0,
        "y": 224.0,
        "width": 230.0,
        "height": 184.0
      }
    }
  ],
  "controls": [
    {
      "label": "A",
      "placement": {
        "x": 56.0,
        "y": 488.0,
        "width": 96.0,
        "height": 96.0
      }
    },
    {
      "label": "B",
      "placement": {
        "x": 552.0,
        "y": 488.0,
        "width": 96.0,
        "height": 96.0
      }
    },
    {
      "label": "C",
      "placement": {
        "x": 1048.0,
        "y": 488.0,
        "width": 96.0,
        "height": 96.0
      }
    },
    {
      "label": "D",
      "placement": {
        "x": 56.0,
        "y": 48.0,
        "width": 96.0,
        "height": 96.0
      }
    },
    {
      "label": "E",
      "placement": {
        "x": 552.0,
        "y": 48.0,
        "width": 96.0,
        "height": 96.0
      }
    },
    {
      "label": "F",
      "placement": {
        "x": 1048.0,
        "y": 48.0,
        "width": 96.0,
        "height": 96.0
      }
    }
  ],
  "endpoints": {
    "0": "DIN",
    "1": "TRS",
    "2": "TRS 1",
    "3": "TRS 2",
    "4": "TRS 3",
    "5": "TRS 4",
    "6": "USB device",
    "7": "USB return",
    "8": "USB host",
    "9": "Hosted MIDI return"
  },
  "scenes": [
    {
      "name": "First Light",
      "midi": [
        3,
        0,
        207,
        0
      ]
    },
    {
      "name": "River Road",
      "midi": [
        3,
        0,
        207,
        1
      ]
    }
  ],
  "files": {
    "files/demo/setup.bin": "/demo/setup.bin",
    "files/demo/session/cntrl/midi/rehearsal-phrase.mid": "/demo/session/cntrl/midi/rehearsal-phrase.mid"
  }
}};
